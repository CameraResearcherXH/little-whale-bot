# services/harness.py
"""QQ ⇄ DeepSeek Harness（DSH）会话桥。

2026-11-24 用户需求：
    「用户反馈那个自己写代码的不好用，想加个 aurabot 里的那种 deepseek harness
      回话链接 QQ 会话……可以直接 QQ 或者 harness 聊天直接修改代码。」

这个模块只做**桥**：
    QQ 消息（主人） → 组装上下文（人格 / 心情 / 好感 / 记忆） → 调 DSH → 结果回 QQ

DSH 的调用方式做成可配置的两条后端（因为我们不绑定某个 DSH 版本）：
    HARNESS_BACKEND=cli   —— 跑一个本地命令（默认）
    HARNESS_BACKEND=http  —— POST 到一个 HTTP 接口

配置（`.env`）：
    CODE_AGENT=harness        打开桥，同时关掉 self_tool
    HARNESS_BACKEND=cli
    HARNESS_CLI=dsh run --cwd {cwd} --session {session} --prompt {prompt}
    HARNESS_URL=http://127.0.0.1:8787/api/chat
    HARNESS_TOKEN=
    HARNESS_CWD=.             工作目录（相对项目根或绝对路径）
    HARNESS_CONTEXT=1         是否带人格/心情/好感/记忆
    HARNESS_OWNER_ONLY=1      只有主人能用
    HARNESS_TIMEOUT=300       单次最长秒数
    HARNESS_MAX_OUTPUT=3000   回给 QQ 的最大字数

安全：
  · 只有主人能触发（`HARNESS_OWNER_ONLY=1`）；
  · 输出会 redact 掉 .env 里的密钥值；
  · 超时 kill 子进程；输出截断。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import httpx

from core import tuning

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = Path(os.getenv("HARNESS_STATE", "data/harness.json"))


def _env(key: str, default: str = "") -> str:
    return str(os.getenv(key, default) or "").strip()


def _cwd() -> Path:
    raw = _env("HARNESS_CWD", ".")
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p
    try:
        return p.resolve()
    except Exception:
        return ROOT


def owner_only() -> bool:
    """HARNESS_OWNER_ONLY（默认 1）：关掉就允许所有人用（不推荐，能改代码）。"""
    return _env("HARNESS_OWNER_ONLY", "1").lower() not in ("0", "false", "off", "no")


def _timeout() -> float:
    return float(tuning.f("HARNESS_TIMEOUT") or 300.0)


def default_template() -> str:
    """没配 HARNESS_CLI 时的默认模板。

    2026-12-05 用户实测：DSH 的**非交互入口是 `dsh headless`**（不是 `dsh run`），
    任务文本是**位置参数**（`dsh headless "把测试跑一遍"`），不是 `--prompt`。
    所以默认就按这个来；参数名如果版本不同，改 HARNESS_CLI 覆盖即可。
    """
    return _env("HARNESS_CLI_DEFAULT") or "{exe} headless {prompt}"


def _strip_ansi(text: str) -> str:
    """去掉终端颜色码 —— headless 会把日志和答案一起打到 stdout。"""
    try:
        return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", str(text or ""))
    except Exception:
        return str(text or "")


def _cli_candidates() -> list:
    """DSH 桌面版**自带** CLI，只是不往 PATH 里装。

    2026-12-05 用户实测 + aurabot README 一致：
        %LOCALAPPDATA%\\Programs\\DeepSeek Harness\\resources\\runtime\\cli\\bin\\dsh.cmd
    所以「桌面版接不上」这个结论是错的 —— 用绝对路径就能跑。
    这里列一串常见位置，`{exe}` 占位符会挑第一个存在的。
    """
    out = []
    explicit = _env("HARNESS_CLI_BIN") or _env("HARNESS_CLI_PATH")
    if explicit:
        out.append(explicit)
    for raw in (_env("HARNESS_CLI_CANDIDATES") or "").split(","):
        raw = raw.strip().strip('"')
        if raw:
            out.append(raw)

    la = _env("LOCALAPPDATA")
    pf = _env("PROGRAMFILES")
    pf86 = _env("PROGRAMFILES(X86)")
    for base in (la and Path(la) / "Programs", Path(pf) if pf else None,
                 Path(pf86) if pf86 else None):
        if not base:
            continue
        for name in ("DeepSeek Harness", "deepseek", "DeepSeek"):
            out.append(str(base / name / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"))
    # 用户机器上装在 D 盘 / 自定义目录的常见写法
    out += [
        r"D:\deepseek\resources\runtime\cli\bin\dsh.cmd",
        r"C:\deepseek\resources\runtime\cli\bin\dsh.cmd",
    ]
    return out


def _split_cmd(tmpl: str) -> list:
    """拆命令行。Windows 上必须 posix=False，否则 `D:\\deepseek` 的反斜杠会被当转义吃掉。"""
    if os.name == "nt":
        parts = shlex.split(tmpl, posix=False)
        out = []
        for p in parts:
            if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'":
                p = p[1:-1]
            out.append(p)
        return out
    return shlex.split(tmpl)


def resolve_exe() -> str:
    """找到能用的 dsh 可执行文件（PATH 里的优先，其次桌面版自带的）。"""
    hit = shutil.which("dsh") or shutil.which("dsh.cmd")
    if hit:
        return hit
    for p in _cli_candidates():
        try:
            if p and Path(p).exists():
                return p
        except Exception:
            continue
    return ""


def _max_output() -> int:
    return int(tuning.i("HARNESS_MAX_OUTPUT") or 3000)


def _load() -> dict:
    try:
        if STATE_FILE.exists():
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
    except Exception:
        pass
    return {}


def _save(d: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        logger.debug(f"[HARNESS] 保存会话失败: {type(e).__name__}: {e}")


def session_of(key: str) -> dict:
    d = _load()
    s = (d.get("sessions") or {}).get(str(key))
    if not isinstance(s, dict):
        s = {"id": f"qq-{uuid.uuid4().hex[:12]}", "created": time.time(), "cwd": str(_cwd())}
        d.setdefault("sessions", {})[str(key)] = s
        _save(d)
    s.setdefault("cwd", str(_cwd()))
    return s


def reset(key: str) -> dict:
    d = _load()
    s = {"id": f"qq-{uuid.uuid4().hex[:12]}", "created": time.time(), "cwd": str(_cwd())}
    d.setdefault("sessions", {})[str(key)] = s
    _save(d)
    return s


def _secret_values() -> list:
    out = []
    for k, v in os.environ.items():
        if not v or len(v) < 8:
            continue
        if any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "COOKIE", "PASS")):
            out.append(v)
    return sorted(set(out), key=len, reverse=True)


def redact(text: str) -> str:
    out = str(text or "")
    for v in _secret_values():
        if v in out:
            out = out.replace(v, "[REDACTED]")
    return out


def build_context(session_key: str, speaker_qq: str = "", speaker_name: str = "",
                  gid: str = "") -> str:
    """给 harness 的一小段背景：人格 / 心情 / 好感 / 白月光 / 相关记忆。"""
    if _env("HARNESS_CONTEXT", "1").lower() in ("0", "false", "off", "no"):
        return ""
    lines = []
    try:
        from . import persona, mood, profiles
        nm = persona.persona_name(session_key)
        if nm:
            lines.append(f"【角色】{nm}")
        try:
            m = mood.get_mood(session_key) or {}
            if m.get("label"):
                lines.append(f"【当前心情】{m['label']}")
        except Exception:
            pass
        if speaker_qq:
            try:
                aw = profiles.get_bond_word(speaker_qq)
                if aw:
                    lines.append(f"【你对{speaker_name or speaker_qq}的好感】{aw}")
            except Exception:
                pass
        if gid:
            try:
                from . import white_moon
                wm = white_moon.render(gid, speaker_qq, speaker_name)
                if wm:
                    lines.append(wm.strip()[:300])
            except Exception:
                pass
        if speaker_qq:
            try:
                from . import memory_v2
                hits = memory_v2.recall("代码 需求 修改", limit=3,
                                        speaker_qq=speaker_qq, gid=gid)
                if hits:
                    lines.append("【相关记忆】" + "；".join(
                        str(h.get("summary") or "")[:60] for h in hits if h.get("summary")))
            except Exception:
                pass
    except Exception:
        pass
    return "\n".join(lines)


async def _call_cli(prompt: str, sess: dict, timeout: float = 0) -> str:
    tmpl = _env("HARNESS_CLI") or default_template()
    if not tmpl:
        return ("还没配置 HARNESS_CLI，也没找到 dsh。\n"
                "在 .env 里写：HARNESS_CLI={exe} headless {prompt}")
    if "{exe}" in tmpl:
        _exe = resolve_exe()
        if not _exe:
            return ("找不到 dsh 可执行文件（HARNESS_CLI 里用了 {exe}）。\n"
                    "桌面版**自带** CLI，一般在：\n"
                    "  %LOCALAPPDATA%\\Programs\\DeepSeek Harness\\resources\\runtime\\cli\\bin\\dsh.cmd\n"
                    "把它填进 HARNESS_CLI_BIN（或 HARNESS_CLI 直接写绝对路径）就行。")
        tmpl = tmpl.replace("{exe}", _exe)
    argv = _split_cmd(tmpl)
    argv = [a.replace("{prompt}", prompt).replace("{cwd}", sess.get("cwd") or str(_cwd()))
               .replace("{session}", sess.get("id") or "") for a in argv]
    # Windows 下 .cmd/.bat 不能直接 exec，要套一层 cmd /c
    if os.name == "nt" and argv and argv[0].lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c"] + argv

    def _run():
        import subprocess
        return subprocess.run(argv, cwd=sess.get("cwd") or str(_cwd()),
                              capture_output=True, text=True, timeout=(timeout or _timeout()))

    try:
        r = await asyncio.to_thread(_run)
    except Exception as e:
        # ⚠️ subprocess 超时抛的是 TimeoutExpired，不是 asyncio.TimeoutError
        if isinstance(e, subprocess.TimeoutExpired):
            return f"harness 超时（>{_timeout():.0f}s），已终止。"
        if isinstance(e, FileNotFoundError):
            exe = (shlex.split(tmpl) or ["?"])[0]
            return (f"找不到命令 `{exe}`（HARNESS_CLI 第一段）。\n"
                    f"· 桌面版一般**不往 PATH 装 CLI**；先在终端敲 `{exe} --help` 看有没有。\n"
                    f"· 没有的话：要么在桌面版设置里打开「命令行 / API」，要么改用 MCP 路线"
                    f"（docs/harness-bridge.md §9）。\n"
                    f"· 也可以先 `/h 自检` 看缺哪一项。")
        return f"harness 启动失败：{type(e).__name__}: {e}"
    out = _strip_ansi(r.stdout or "").strip()
    err = _strip_ansi(r.stderr or "").strip()
    if r.returncode != 0 and not out:
        return f"harness 退出码 {r.returncode}：{(err or '(无输出)')[:800]}"
    return out or err or "（harness 没有输出）"


async def _call_http(prompt: str, sess: dict, timeout: float = 0) -> str:
    url = _env("HARNESS_URL")
    if not url:
        return "还没配置 HARNESS_URL（或者把 HARNESS_BACKEND 改成 cli）。"
    headers = {"Content-Type": "application/json"}
    token = _env("HARNESS_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {"prompt": prompt, "session_id": sess.get("id"), "cwd": sess.get("cwd")}
    try:
        async with httpx.AsyncClient(timeout=(timeout or _timeout())) as c:
            r = await c.post(url, json=payload, headers=headers)
        if r.status_code >= 400:
            return f"harness HTTP {r.status_code}：{r.text[:400]}"
        try:
            d = r.json()
        except Exception:
            return r.text
        if isinstance(d, dict):
            for k in ("reply", "output", "text", "content", "message"):
                if d.get(k):
                    return str(d[k])
            return json.dumps(d, ensure_ascii=False)[:1000]
        return str(d)
    except Exception as e:
        return f"harness 请求失败：{type(e).__name__}: {e}"


async def run_prompt(session_key: str, prompt: str, *, with_context: bool = False,
                     speaker_qq: str = "", speaker_name: str = "",
                     gid: str = "", max_chars: int = 0,
                     tag: str = "", timeout: float = 0) -> str:
    """把一段 prompt 交给 harness 跑，返回原文（不加工、不兜底文案）。

    2026-12-05 从 `ask()` 里拆出来，给「IDE 接管聊天」复用：
    接管那条路要自己拼 prompt、自己决定超时和截断，不能吃 `ask()` 的
    「要改什么？」兜底文案。
    """
    sess = session_of(session_key)
    ctx = build_context(session_key, speaker_qq, speaker_name, gid) if with_context else ""
    full = f"{ctx}\n\n{prompt}" if ctx else prompt
    backend = _env("HARNESS_BACKEND", "cli").lower()
    if backend == "http":
        out = await _call_http(full, sess, timeout=timeout)
    else:
        out = await _call_cli(full, sess, timeout=timeout)
    out = redact(out).strip()
    sess["last"] = time.time()
    if tag:
        sess["last_tag"] = str(tag)[:40]
    d = _load()
    d.setdefault("sessions", {})[str(session_key)] = sess
    _save(d)
    cap = int(max_chars or _max_output())
    if len(out) > cap:
        out = out[:cap] + f"\n…（输出太长，截到 {cap} 字）"
    return out


async def ask(session_key: str, prompt: str, *, speaker_qq: str = "",
              speaker_name: str = "", gid: str = "") -> str:
    """把一条需求交给 harness，返回可以直接发到 QQ 的文本。"""
    p = str(prompt or "").strip()
    if not p:
        return "要改什么？把需求写清楚一点。"
    out = await run_prompt(
        session_key, f"【任务】{p}", with_context=True,
        speaker_qq=speaker_qq, speaker_name=speaker_name, gid=gid, tag="ask")
    return out or "（harness 没有输出）"


def probe() -> str:
    """`/h 自检`：一条命令看清「这个 harness 到底能不能接」。

    2026-11-24 用户：很多人用的是 **桌面版**，桌面版通常
      · 不往 PATH 装 `dsh` CLI；
      · 登录 token 存在它自己的配置里，不导出给第三方；
      · 不一定开 HTTP 接口。
    所以桥接前先探一遍，别让用户对着「退出码 127」猜。
    """
    backend = _env("HARNESS_BACKEND", "cli").lower()
    tmpl = _env("HARNESS_CLI")
    url = _env("HARNESS_URL")
    token = _env("HARNESS_TOKEN")
    lines = ["🧰 Harness 自检", f"· 后端：{backend}"]

    exe = ""
    path = ""
    _eff = tmpl or default_template()
    try:
        if "{exe}" in _eff:
            path = resolve_exe()
            exe = path or "{exe}"
        else:
            exe = (_split_cmd(_eff) or [""])[0]
            path = shutil.which(exe) or (exe if Path(exe).exists() else "")
    except Exception:
        exe = ""
    if not tmpl:
        lines.append(f"· CLI 模板：未配置，用默认 `{_eff}`")
    if not exe:
        lines.append("· CLI 模板：❌ 解析不出命令")
    else:
        lines.append(f"· CLI 命令 `{exe}`：{path or '❌ 找不到'}")
        if path:
            try:
                _run = ["cmd", "/c", exe] if (os.name == "nt"
                                              and exe.lower().endswith((".cmd", ".bat"))) else [exe]
                r = subprocess.run(_run + ["--help"], capture_output=True,
                                   text=True, timeout=15)
                head = _strip_ansi(r.stdout or r.stderr or "").strip().splitlines()[:2]
                lines.append(f"· `--help`：退出码 {r.returncode}｜"
                             + " / ".join(head)[:160])
            except Exception as e:
                lines.append(f"· `--help` 失败：{type(e).__name__}: {str(e)[:100]}")
            # 2026-12-05：非交互入口是 `dsh headless`，单独探一次
            try:
                r2 = subprocess.run(_run + ["headless", "--help"], capture_output=True,
                                    text=True, timeout=15)
                head2 = _strip_ansi(r2.stdout or r2.stderr or "").strip().splitlines()[:3]
                lines.append(f"· `headless --help`：退出码 {r2.returncode}｜"
                             + " / ".join(head2)[:200])
            except Exception as e:
                lines.append(f"· `headless --help` 失败：{type(e).__name__}: {str(e)[:100]}")

    # 桌面版自带 CLI（2026-12-05 更正：不是「接不上」）
    _det = resolve_exe()
    lines.append(f"· 桌面版自带 CLI：{_det or '❌ 没找到'}"
                 + ("" if _det else
                    "（找过 PATH、%LOCALAPPDATA%\\Programs\\DeepSeek Harness\\"
                    "resources\\runtime\\cli\\bin\\dsh.cmd、D:\\deepseek\\…）"))
    lines.append(f"· 当前模板：{tmpl or default_template()}"
                 + ("（默认）" if not tmpl else ""))
    if _det and not tmpl:
        lines.append(f"· 可直接填：HARNESS_CLI={{exe}} headless {{prompt}}"
                     f"\n  HARNESS_CLI_BIN={_det}")

    lines.append(f"· HTTP 地址：{url or '❌ 没配 HARNESS_URL'}")
    lines.append(f"· Token：{'✅ 已配' if token else '❌ 没配（桌面版一般不在设置里给 token）'}")
    if url:
        try:
            r = httpx.get(url, timeout=5)
            lines.append(f"· 探测 {url}：HTTP {r.status_code}"
                         + ("（405 也算通，只是只收 POST）" if r.status_code == 405 else ""))
        except Exception as e:
            lines.append(f"· 探测 {url} 失败：{type(e).__name__}")

    ok_cli = bool(path)
    ok_http = bool(url and token)
    if backend == "http":
        lines.append("→ " + ("HTTP 看起来可用，可以发 `/h 测试一下`"
                             if ok_http else
                             "HTTP 缺地址或 token；改用 cli，或按 docs/harness-bridge.md §9 走 MCP"))
    else:
        lines.append("→ " + ("CLI 看起来可用，可以发 `/h 测试一下`"
                             if ok_cli else
                             "CLI 找不到命令。桌面版**自带** CLI："
                             "%LOCALAPPDATA%\\Programs\\DeepSeek Harness\\resources\\runtime\\cli\\bin\\dsh.cmd，"
                             "把它填进 HARNESS_CLI_BIN；只有「bot 和 IDE 不在同一台机器」时才需要 HTTP/MCP"
                             "（见 docs/harness-bridge.md §9）"))
    return "\n".join(lines)


def status(session_key: str) -> str:
    sess = session_of(session_key)
    return (
        "🧰 Harness 桥\n"
        f"· 后端：{_env('HARNESS_BACKEND', 'cli')}\n"
        f"· 模板：{_env('HARNESS_CLI') or default_template()}"
        f"{'' if _env('HARNESS_CLI') else '（默认 headless）'}\n"
        f"· 会话：{sess.get('id')}\n"
        f"· 工作目录：{sess.get('cwd')}\n"
        f"· 超时：{_timeout():.0f}s｜最大输出：{_max_output()} 字\n"
        f"· 上下文：{'开' if _env('HARNESS_CONTEXT', '1') not in ('0','false','off','no') else '关'}\n"
        f"· 仅主人：{'是' if _env('HARNESS_OWNER_ONLY', '1') not in ('0','false','off','no') else '否'}"
    )
