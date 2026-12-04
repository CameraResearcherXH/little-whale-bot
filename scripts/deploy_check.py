#!/usr/bin/env python3
# scripts/deploy_check.py
"""部署体检：一条命令告诉你「这台机器现在能跑什么、还缺什么」。

用法：
    python3 scripts/deploy_check.py              # 人看的表格
    python3 scripts/deploy_check.py --json       # 机器读（给 IDE / CI）
    python3 scripts/deploy_check.py --write-env  # 把推荐开关追加到 .env（只加缺的）

它检查：
  · Python 版本、必需/可选依赖、ffmpeg
  · .env 是否存在、白名单/主人/模型 key 是否配
  · 三种部署形态：
      A. 全云 API（最省事，本地 BM25 检索）
      B. 本地 Ollama 小模型（qwen2.5 + bge-m3，本地复盘/向量检索）
      C. 算力机 node（画图/翻唱/TTS/复盘全在 node）
  · 本地画图 ComfyUI / 本地 TTS edge-tts / 本地翻唱命令
  · 三方插件需要的 data/cookie（pixiv / 网易云 / Tavily）
  · 磁盘空间、数据目录可写

退出码：0 = 至少能跑；1 = 有阻断项（没模型 key / 没白名单）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, WARN, BAD, INFO = "✅", "⚠️", "❌", "·"
rows: list[tuple[str, str, str, str]] = []   # (level, 分类, 项目, 说明)
blocking: list[str] = []
NODE_ONLINE = False
HW_REC: dict = {}


def add(level: str, cat: str, item: str, msg: str = "", *, block: bool = False):
    rows.append((level, cat, item, msg))
    if block and level == BAD:
        blocking.append(f"{item}：{msg}")


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _env_file() -> dict:
    p = ROOT / ".env"
    d = {}
    if not p.exists():
        return d
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return d


ENV = _env_file()
# 让 services.providers / capabilities 也能看到 .env（它们读 os.environ）。
# 不覆盖调用方已经 export 的值。
for _k, _v in ENV.items():
    if _v:
        os.environ.setdefault(_k, _v)


def ev(key: str, default: str = "") -> str:
    return (os.getenv(key) or ENV.get(key) or default).strip()


def http_ok(url: str, timeout: float = 2.5) -> tuple[bool, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "qqbot-deploy-check"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return True, f"HTTP {e.code}"      # 有响应就算服务在听
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:80]}"


def tcp_ok(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


# ================= 1. 运行环境 =================
def check_runtime():
    v = sys.version_info
    if v >= (3, 10):
        add(OK, "运行环境", "Python", f"{v.major}.{v.minor}.{v.micro}")
    else:
        add(BAD, "运行环境", "Python", f"{v.major}.{v.minor}（需要 ≥3.10）", block=True)

    req = {
        "nonebot": "nonebot2", "httpx": "httpx", "aiohttp": "aiohttp",
        "PIL": "Pillow", "pypinyin": "pypinyin（谐音理解，可选）",
    }
    for mod, name in req.items():
        try:
            __import__(mod)
            add(OK, "依赖", name, "已安装")
        except Exception:
            lvl = WARN if mod in ("PIL", "pypinyin") else BAD
            add(lvl, "依赖", name, "没装（pip install -r requirements.txt）",
                block=(lvl == BAD))

    for exe in ("ffmpeg", "ffprobe"):
        p = shutil.which(exe)
        add(OK if p else WARN, "依赖", exe,
            p or "没装（翻唱/语音/视频抽帧需要；apt install ffmpeg）")

    try:
        import edge_tts  # noqa: F401
        add(OK, "依赖", "edge-tts", "已安装（本地语音可用）")
    except Exception:
        add(WARN, "依赖", "edge-tts", "没装（想用本地语音：pip install edge-tts）")


# ================= 2. 配置 =================
def check_config():
    p = ROOT / ".env"
    add(OK if p.exists() else WARN, "配置", ".env",
        "存在" if p.exists() else "没有 .env（cp .env.example .env 再填）")

    groups = ev("ALLOWED_GROUPS")
    priv = ev("ALLOWED_PRIVATE")
    owner = ev("OWNER_QQ") or ev("SUPERUSERS")
    add(OK if groups else WARN, "配置", "ALLOWED_GROUPS",
        groups[:60] or "空 → 所有群都不回")
    add(OK if priv else WARN, "配置", "ALLOWED_PRIVATE",
        priv[:60] or "空 → 所有私聊都不回")
    add(OK if owner else BAD, "配置", "OWNER_QQ/SUPERUSERS",
        owner[:60] or "空 → 没有主人，管理命令全不可用", block=True)

    # 主聊天模型：provider 注册表会自己找 key
    try:
        from services import providers
        rp = providers.resolve("roleplay")
        key = str(rp.get("api_key") or "")
        add(OK if key else BAD, "配置", "主聊天模型",
            f"{rp.get('provider')}/{rp.get('model')}" +
            ("" if key else " → 没 key（ROLEPLAY_API_KEY / DEEPSEEK_API_KEY / XAI_API_KEY）"),
            block=not key)
        vp = providers.resolve("vision")
        vkey = str(vp.get("api_key") or "")
        add(OK if vkey else WARN, "配置", "识图模型",
            f"{vp.get('provider')}/{vp.get('model')}" +
            ("" if vkey else " → 没 key（图片只会存占位）"))
    except Exception as e:
        add(WARN, "配置", "模型 provider", f"读取失败：{type(e).__name__}: {e}")

    try:
        from services import budget_guard as bg
        add(INFO, "配置", "每日额度",
            f"默认 {int(bg.DEFAULT_QUOTA)} tokens/群/人"
            if bg.DEFAULT_QUOTA > 0 else "未设默认额度")
    except Exception:
        pass


# ================= 3. 硬件 + 三种部署形态 =================
def check_hardware():
    global HW_REC
    try:
        from services import hardware
        prof = hardware.detect(ROOT)
        HW_REC = hardware.recommend(prof)
        add(INFO, "硬件", "本机", prof.summary())
        if HW_REC.get("model"):
            add(OK, "硬件", "推荐本地模型",
                f"{HW_REC['model']}（{HW_REC['why']}）")
        else:
            add(WARN, "硬件", "推荐本地模型",
                "不建议跑本地模型；子 agent 走云端或 node")
        add(INFO, "硬件", "推荐子 agent 超时",
            f"{float(HW_REC.get('agent_timeout') or 2.5):g}s")
    except Exception as e:
        add(WARN, "硬件", "探测失败", f"{type(e).__name__}: {e}")


def check_modes():
    global NODE_ONLINE
    try:
        from services import capabilities as cap
    except Exception as e:
        add(WARN, "能力", "capabilities", f"读取失败：{type(e).__name__}: {e}")
        return

    add(INFO, "能力", "总开关", f"NODE_COMPUTE={1 if cap.master() else 0}")

    # node
    base = ev("AGENT_BASE_URL")
    if base:
        ok, info = http_ok(base.rstrip("/") + "/")
        NODE_ONLINE = ok
        add(OK if ok else WARN, "算力机", "AGENT_BASE_URL", f"{base}（{info}）")
    else:
        add(INFO, "算力机", "AGENT_BASE_URL", "未填（走本地模式）")

    # 本地 Ollama
    llm = ev("LOCAL_LLM_URL", "http://127.0.0.1:11434/v1/chat/completions")
    parsed = urlparse(llm)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 11434
    if tcp_ok(host, port):
        ok, info = http_ok(f"http://{host}:{port}/api/tags")
        models = []
        if ok:
            try:
                with urllib.request.urlopen(
                        f"http://{host}:{port}/api/tags", timeout=3) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore") or "{}")
                    models = [str(m.get("name") or "") for m in (data.get("models") or [])]
            except Exception:
                pass
        add(OK, "本地模型", "Ollama", f"{host}:{port}（{len(models)} 个模型）")
        want = ev("LOCAL_LLM_MODEL") or str(HW_REC.get("model") or "")
        if want:
            has = any(m == want or m.startswith(want.split(":")[0]) for m in models)
            add(OK if has else WARN, "本地模型", want,
                "已拉取" if has else f"没找到（ollama pull {want}）")
            agent = ev("LOCAL_AGENT_MODEL") or want
            has_a = any(m == agent or m.startswith(agent.split(":")[0]) for m in models)
            add(OK if has_a else WARN, "本地模型", f"子 agent：{agent}",
                "已拉取" if has_a else f"没找到（ollama pull {agent}）")
        else:
            add(INFO, "本地模型", "推荐", "本机不建议跑本地模型")
        emb = ev("LOCAL_EMBED_MODEL", "bge-m3")
        has_e = any(m == emb or m.startswith(emb.split(":")[0]) for m in models)
        add(OK if has_e else WARN, "本地模型", emb,
            "已拉取（可建向量索引）" if has_e else f"没找到（ollama pull {emb}）")
    else:
        add(INFO, "本地模型", "Ollama",
            f"{host}:{port} 没在听（没有也能跑：纯 BM25 + 云端模型）")

    # 本地画图
    comfy = ev("LOCAL_COMFY_URL")
    if comfy:
        ok, info = http_ok(comfy.rstrip("/") + "/system_stats")
        add(OK if ok else WARN, "本地画图", "ComfyUI", f"{comfy}（{info}）")
    else:
        add(INFO, "本地画图", "ComfyUI", "未配 LOCAL_COMFY_URL")

    # 本地翻唱 / TTS
    add(OK if ev("LOCAL_COVER_CMD") else INFO, "本地翻唱", "LOCAL_COVER_CMD",
        ev("LOCAL_COVER_CMD") or "未配（/翻唱 不可用，点歌仍可用）")
    try:
        import edge_tts  # noqa: F401
        add(OK, "本地语音", "edge-tts", ev("LOCAL_TTS_VOICE", "zh-CN-XiaoxiaoNeural"))
    except Exception:
        add(INFO, "本地语音", "edge-tts", "没装，会退回云端 CosyVoice")
    add(OK if ev("DASHSCOPE_API_KEY") else INFO, "云端语音", "DASHSCOPE_API_KEY",
        "已配" if ev("DASHSCOPE_API_KEY") else "未配（云端 TTS 不可用）")

    # 逐项打印
    for r in cap.summary():
        side = "算力机" if r["node"] else "本地"
        note = "" if r["local_ready"] else f"｜本地未就绪：{r['why']}"
        add(INFO, "能力明细", f"{r['name']}（{r['env']}）", side + note)


# ================= 4. 数据 / 三方 =================
def check_data():
    dirs = ["data", "data/temp_files", "data/temp_draw", "data/temp_audio",
            "data/temp_tts", "data/stickers", "data/profiles"]
    for d in dirs:
        p = ROOT / d
        try:
            p.mkdir(parents=True, exist_ok=True)
            test = p / ".write_test"
            test.write_text("ok", encoding="utf-8")
            test.unlink(missing_ok=True)
            add(OK, "数据目录", d, "可写")
        except Exception as e:
            add(BAD, "数据目录", d, f"不可写：{e}", block=True)

    try:
        total, used, free = shutil.disk_usage(str(ROOT))
        gb = free / 1024 ** 3
        add(OK if gb > 2 else WARN, "磁盘", "剩余空间", f"{gb:.1f} GB")
    except Exception:
        pass

    for name, p in (("长期记忆 index", "data/memory/index.json"),
                    ("档案库", "data/archive.db"),
                    ("表情库", "data/stickers")):
        add(OK if (ROOT / p).exists() else INFO, "数据", name,
            "已有" if (ROOT / p).exists() else f"还没有（{p}，运行后自动生成）")

    if ev("LOCAL_RAG_VECTOR").lower() in ("1", "true", "yes", "on"):
        idx = ROOT / "data/local_rag/index.json"
        add(OK if idx.exists() else WARN, "本地RAG", "向量索引",
            "已建" if idx.exists()
            else "LOCAL_RAG_VECTOR=1 但没索引：先 ollama pull bge-m3 && "
                 "python3 scripts/local_rag_index.py")

    # 三方插件
    add(OK if ev("PIXR_COOKIE") else INFO, "三方插件", "PIXR_COOKIE",
        "已配（pixiv 搜图）" if ev("PIXR_COOKIE")
        else "未配；需要时跑 scripts/pixiv_get_cookie.py，把 PHPSESSID 填进 .env")
    ne = ev("NETEASE_API", "http://127.0.0.1:3000")
    parsed = urlparse(ne)
    ok = tcp_ok(parsed.hostname or "127.0.0.1", parsed.port or 3000) if parsed.hostname else False
    add(OK if ok else INFO, "三方插件", "NETEASE_API", f"{ne}（{'在线' if ok else '未启动，点歌/翻唱搜歌需要'}）")
    add(OK if ev("TAVILY_API_KEY") else INFO, "三方插件", "TAVILY_API_KEY",
        "已配（联网搜索）" if ev("TAVILY_API_KEY") else "未配（[[SEARCH]] 联网搜索不可用）")
    for k in ("GLM_API_KEY", "DASHSCOPE_API_KEY"):
        add(INFO, "三方插件", k, "已配" if ev(k) else "未配（可选）")


# ================= 5. 推荐配置 =================
def recommend() -> list[str]:
    try:
        from services import capabilities as cap
        master = cap.master()
    except Exception:
        master = True
    ollama = tcp_ok("127.0.0.1", 11434)
    node = NODE_ONLINE
    lines = ["# ===== deploy_check 推荐（复制到 .env，按需删改）====="]
    if node:
        lines += ["NODE_COMPUTE=1", "# 算力机在线：下面保持 1（或按需关掉某项）"]
    else:
        lines += ["NODE_COMPUTE=0", "NODE_RAG=0", "NODE_LIBRARY=0",
                  "NODE_REFLECT=0", "NODE_DRAW=0", "NODE_COVER=0", "NODE_TTS=0"]
        if ev("AGENT_BASE_URL"):
            lines += ["# 注意：AGENT_BASE_URL 填了但连不上，先按本地跑；"
                      "node 起来后再把 NODE_COMPUTE 改回 1"]
    if ollama:
        model = ev("LOCAL_LLM_MODEL") or str(HW_REC.get("model") or "")
        if model:
            agent = ev("LOCAL_AGENT_MODEL") or model
            timeout = ev("LOCAL_AGENT_TIMEOUT") or str(
                HW_REC.get("agent_timeout") or 2.5)
            lines += [
                "LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions",
                f"LOCAL_LLM_MODEL={model}",
                f"LOCAL_AGENT_MODEL={agent}",
                f"LOCAL_AGENT_TIMEOUT={timeout}",
                f"LOCAL_RAG_VECTOR={1 if HW_REC.get('vector') else 0}",
                "LOCAL_EMBED_MODEL=bge-m3",
                "LOCAL_REFLECT_PROVIDER=profile",
                "# 建向量索引：python3 scripts/local_rag_index.py",
            ]
        else:
            lines += [
                "# 本机不建议跑本地模型；子 agent 走云端或 node",
                "LOCAL_RAG_VECTOR=0",
            ]
    else:
        model = ev("LOCAL_LLM_MODEL") or str(HW_REC.get("model") or "")
        if model:
            lines += [
                "LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions",
                f"LOCAL_LLM_MODEL={model}",
                f"LOCAL_AGENT_MODEL={ev('LOCAL_AGENT_MODEL') or model}",
                f"LOCAL_AGENT_TIMEOUT={HW_REC.get('agent_timeout') or 2.5}",
                f"LOCAL_RAG_VECTOR={1 if HW_REC.get('vector') else 0}",
                "LOCAL_EMBED_MODEL=bge-m3",
                f"# 先装 Ollama 并拉模型：ollama pull {model}",
            ]
        else:
            lines += ["LOCAL_RAG_VECTOR=0",
                      "# 没装 Ollama：检索走 BM25；复盘走云端 provider"]
    lines += ["LLM_QUOTA_DEFAULT=1000000"]
    if not ev("LOCAL_COMFY_URL"):
        lines += ["# LOCAL_COMFY_URL=http://127.0.0.1:8188   # 本机 ComfyUI 画图"]
    if not ev("LOCAL_COVER_CMD"):
        lines += ["# LOCAL_COVER_CMD=scripts/local_cover_demucs_rvc.sh   # 本地翻唱"]
    return lines


def write_env(lines: list[str]) -> str:
    p = ROOT / ".env"
    old = p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""
    block = "\n".join(lines) + "\n"
    if "# ===== deploy_check 推荐" in old:
        return "已存在 deploy_check 推荐块，未重复写入"
    p.write_text(old.rstrip() + "\n\n" + block, encoding="utf-8")
    return f"已追加到 {p}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-env", action="store_true")
    args = ap.parse_args()

    check_runtime()
    check_config()
    check_hardware()
    check_modes()
    check_data()

    rec = recommend()
    if args.write_env:
        print(write_env(rec))

    if args.json:
        print(json.dumps({
            "ok": not blocking,
            "blocking": blocking,
            "rows": [{"level": a, "cat": b, "item": c, "msg": d} for a, b, c, d in rows],
            "recommend": rec,
            "ts": time.time(),
        }, ensure_ascii=False, indent=2))
        return 0 if not blocking else 1

    print("=" * 72)
    print("  QQ-Grok-Bot 部署体检")
    print("=" * 72)
    cat = ""
    for level, c, item, msg in rows:
        if c != cat:
            print(f"\n【{c}】")
            cat = c
        print(f"  {level} {item:<28} {msg}")
    print("\n" + "-" * 72)
    print("推荐配置：")
    for line in rec:
        print("  " + line)
    print("-" * 72)
    if blocking:
        print(f"\n❌ 有 {len(blocking)} 个阻断项，先处理：")
        for b in blocking:
            print("  · " + b)
        return 1
    print("\n✅ 没有阻断项。启动：python3 bot.py（或 docker compose up -d）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
