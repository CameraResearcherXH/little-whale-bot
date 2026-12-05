# services/ide_takeover.py
"""IDE 接管聊天（2026-12-05 用户需求）。

用户原话：
    「我需要增加一个开关，打开后接 harness 这种 IDE，给他们输入或者拿他们输出，
      就像 aurabot 那样。如果打开就是走 IDE 接管；如果关闭就要填 API，API 来回复。」

所以这个模块只干一件事：**决定「这一句回复由谁来写」**。

    开关 ON   → 把「最近对话 + 这句消息 + 人设」喂给 harness（IDE），
                拿它的输出直接当 QQ 回复；失败/超时 → 自动回退 API。
    开关 OFF  → 原样走 `services/llm.py` 的 API 链路（现在线上的行为）。

开关存 `data/ide_takeover.json`（运行时可切，不用重启），
环境变量 `IDE_TAKEOVER=1` 只作为**初始默认值**。

配置（.env）：
    IDE_TAKEOVER=0              初始是否打开（默认关）
    IDE_TAKEOVER_TIMEOUT=90     单条最长等待秒数（IDE 比 API 慢很多）
    IDE_TAKEOVER_MAX_CHARS=300  回复最多多少字（超了截断）
    IDE_TAKEOVER_SCOPE=all      all / private / owner
    IDE_TAKEOVER_HISTORY=8      带给 IDE 的最近对话条数
    IDE_TAKEOVER_FALLBACK=1     失败/超时是否回退 API（0 = 直接不发）

为什么要有回退：IDE 一次要几十秒，卡住时不能让群里一直等，
所以超时就走 API 先回一句，日志里留 `[IDE] 接管失败 → 回退 API`。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

STATE_FILE = Path(os.getenv("IDE_TAKEOVER_STATE", "data/ide_takeover.json"))

# 同一个会话同时只允许一条在跑：IDE 慢，堆起来会把整个群拖住
_INFLIGHT: set = set()


def _env(key: str, default: str = "") -> str:
    return str(os.getenv(key, default) or "").strip()


def _truthy(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "on", "yes", "开", "是")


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
        STATE_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    except Exception as e:
        logger.debug(f"[IDE] 保存开关失败: {type(e).__name__}: {e}")


def enabled() -> bool:
    """当前是否 IDE 接管。运行时文件优先，其次环境变量。"""
    d = _load()
    if "on" in d:
        return bool(d.get("on"))
    return _truthy(_env("IDE_TAKEOVER", "0"))


def set_enabled(on: bool, by: str = "") -> bool:
    d = _load()
    d["on"] = bool(on)
    d["by"] = str(by or "")[:24]
    d["at"] = time.time()
    _save(d)
    logger.info(f"[IDE] 接管{'开启' if on else '关闭'}（by {by or '-'}）")
    return bool(on)


def _timeout() -> float:
    try:
        return max(10.0, float(_env("IDE_TAKEOVER_TIMEOUT", "120") or 120))
    except Exception:
        return 120.0


def _max_chars() -> int:
    try:
        return max(20, int(float(_env("IDE_TAKEOVER_MAX_CHARS", "300") or 300)))
    except Exception:
        return 300


def _history_n() -> int:
    try:
        return max(0, min(30, int(float(_env("IDE_TAKEOVER_HISTORY", "8") or 8))))
    except Exception:
        return 8


def _fallback() -> bool:
    return _truthy(_env("IDE_TAKEOVER_FALLBACK", "1"))


def scope() -> str:
    """all / private / owner —— 哪些会话走 IDE。"""
    return (_env("IDE_TAKEOVER_SCOPE", "all") or "all").lower()


def _in_scope(key: str) -> bool:
    sc = scope()
    if sc == "all":
        return True
    if sc == "private":
        return str(key).startswith("private")
    if sc == "owner":
        return True          # 主人判定在调用方做，这里不拦
    return True


def _clean(out: str) -> str:
    """把 IDE 输出收拾成「一条能直接发的消息」。"""
    t = str(out or "").strip()
    if not t:
        return ""
    # 去掉 ``` 围栏（IDE 很爱把话包进代码块）
    if t.startswith("```"):
        lines = [ln for ln in t.splitlines() if not ln.strip().startswith("```")]
        t = "\n".join(lines).strip()
    # 去掉「回复：」「要发的话：」这类前缀
    for pre in ("回复：", "回复:", "要发的话：", "要发的话:", "REPLY:", "Reply:"):
        if t.startswith(pre):
            t = t[len(pre):].strip()
    # 只取第一段（空行前），多段多半是它在解释
    if "\n\n" in t:
        t = t.split("\n\n", 1)[0].strip()
    # 去掉整体包着的引号
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'“”「」":
        t = t[1:-1].strip()
    cap = _max_chars()
    if len(t) > cap:
        t = t[:cap].rstrip()
    return t


def build_prompt(key: str, text: str, **kw) -> str:
    """拼给 IDE 的 prompt：人设 + 最近对话 + 这句消息 + 输出要求。"""
    lines: list = []
    try:
        from . import persona
        nm = persona.persona_name(key)
        if nm:
            lines.append(f"【你是谁】{nm}")
    except Exception:
        pass
    try:
        from . import mood
        m = mood.get_mood(key) or {}
        if m.get("label"):
            lines.append(f"【当前心情】{m['label']}")
    except Exception:
        pass
    try:
        from . import profiles
        sp = str(kw.get("speaker_qq") or "")
        if sp:
            nm2 = str(kw.get("speaker_name") or sp)
            aff = profiles.get_affinity(sp)
            word = profiles.get_bond_word(sp) or ""
            lines.append(f"【你对{nm2}的好感】{aff:+.2f}"
                         + (f"（{word}）" if word else ""))
    except Exception:
        pass

    hist = kw.get("group_context") or kw.get("history") or []
    if not isinstance(hist, (list, tuple)):
        hist = []
    n = _history_n()
    if hist and n:
        lines.append("【最近对话】")
        for h in list(hist)[-n:]:
            s = str(h).replace("\n", " ").strip()
            if s:
                lines.append(s[:160])

    sp_name = str(kw.get("speaker_name") or kw.get("speaker_qq") or "")
    lines.append(f"【现在要回的消息】{sp_name + '：' if sp_name else ''}{text}")

    # 工具：只在配了 IDE_TOOL_TOKEN 时给（auraBot 是往 DSH 里注册全局工具，
    # 我们进程外接不上，所以用一条带 token 的本地 HTTP 口给她）。
    tk = _env("IDE_TOOL_TOKEN")
    if tk:
        url = _env("IDE_TOOL_URL", "http://127.0.0.1:8080")
        lines.append(
            f"【她的工具（可选）】清单：GET {url}/ide/tools ；执行：POST {url}/ide/tool "
            f'body {{"name":"工具名","args":{{}}}} ，都要带 Header: Authorization: Bearer {tk}。'
            "要查记忆/天气/图/歌这些就调，调完再输出要发的话；不想调就直接回。")

    lines.append(
        "【要求】直接输出要发到 QQ 的那**一句话**（1~3 句、口语、别用 markdown、"
        "别解释你在做什么、别加引号）。不确定就短一点。")
    # IDE 模式独有（用户 2026-12-05）：「让她尽量不要思考那么多」。
    # API 链路有 thinking 预算/工具规划，IDE 是整套 agent，很容易对一句
    # 「在吗」写出一篇分析，所以这里明着压。
    lines.append(
        "【别想太多】这就是日常聊天：不要分析意图、不要列方案、不要自检、不要写代码、"
        "不要输出思考过程。凭感觉回一句就行，宁可短、宁可普通。")
    return "\n".join(lines)


async def take_reply(key: str, text: str, **kw) -> str:
    """让 IDE 写这条回复。返回 "" 表示没接住（调用方回退 API）。"""
    if not enabled() or not _in_scope(key):
        return ""
    if key in _INFLIGHT:
        logger.info(f"[IDE] {key} 上一条还没跑完，这条直接走 API")
        return ""
    _INFLIGHT.add(key)
    try:
        from . import harness
        prompt = build_prompt(key, text, **kw)
        t0 = time.time()
        raw = await harness.run_prompt(
            f"ide_{key}", prompt, with_context=False,
            speaker_qq=str(kw.get("speaker_qq") or ""),
            speaker_name=str(kw.get("speaker_name") or ""),
            gid=str(kw.get("gid") or ""),
            max_chars=_max_chars() * 4, tag="takeover", timeout=_timeout())
        # harness 的「配置缺失/超时/退出码」也是字符串返回，别当成回复发出去
        for mark in ("还没配置 HARNESS_CLI", "还没配置 HARNESS_URL",
                     "找不到命令", "harness 超时", "harness 退出码",
                     "harness 启动失败", "harness 请求失败", "harness HTTP"):
            if mark in raw:
                logger.warning(f"[IDE] 后端未就绪（{mark}）→ 回退 API")
                return ""
        out = _clean(raw)
        dt = time.time() - t0
        if not out:
            logger.warning(f"[IDE] {key} 空输出（{dt:.1f}s）→ 回退 API")
            return ""
        logger.info(f"[IDE] {key} 接管成功（{dt:.1f}s，{len(out)} 字）：{out[:40]}")
        return out
    except Exception as e:
        logger.warning(f"[IDE] 接管失败 {type(e).__name__}: {e} → 回退 API")
        return ""
    finally:
        _INFLIGHT.discard(key)


def should_fallback() -> bool:
    return _fallback()


def backend_ready() -> bool:
    """IDE 后端配好没有（CLI 模板或 HTTP 地址，二选一）。"""
    if _env("HARNESS_BACKEND", "cli").lower() == "http":
        return bool(_env("HARNESS_URL"))
    return bool(_env("HARNESS_CLI"))


def status() -> str:
    d = _load()
    on = enabled()
    return (
        "🧠 IDE 接管\n"
        f"· 状态：{'开（回复由 IDE 写）' if on else '关（回复走 API）'}"
        + (f"\n· 最后改动：{d.get('by') or '-'} @ "
           f"{time.strftime('%m-%d %H:%M', time.localtime(float(d.get('at') or 0)))}"
           if d.get("at") else "")
        + f"\n· 范围：{scope()}｜超时：{_timeout():.0f}s｜最多 {_max_chars()} 字"
        + f"\n· 失败回退 API：{'是' if _fallback() else '否'}"
        + f"\n· 后端：{_env('HARNESS_BACKEND', 'cli')}"
        + (f"｜命令：{(_env('HARNESS_CLI') or '{exe} headless {prompt}')[:60]}")
        + (f"｜地址：{_env('HARNESS_URL')}" if _env("HARNESS_URL") else "")
        + ("" if backend_ready() else
           "\n⚠️ 后端还没配：打开接管后会全部回退 API"
           "（配 HARNESS_CLI 或 HARNESS_URL，见 docs/harness-bridge.md）")
        + (f"\n· 工具口：GET {_env('IDE_TOOL_URL', 'http://127.0.0.1:8080')}/ide/tools"
           "（已配 token）" if _env("IDE_TOOL_TOKEN") else
           "\n· 工具口：未开（配 IDE_TOOL_TOKEN 才给她调工具）")
    )
