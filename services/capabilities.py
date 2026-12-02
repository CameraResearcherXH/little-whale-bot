# services/capabilities.py
"""能力开关：每个功能「走算力机（node）还是走本地」。

用户 2026-12-02 的要求：
  「我们的几个分类的 RAG、风格、tool、记忆、档案、图书馆……
    env 里写 1 或者 0，1 是用 node，0 是用本地的。
    包括翻唱画图，以及 node 上所有内容都本地写一份，
    这样以后提交后用户可以直接只改 env 里的开关直接用。」

命名（全部 1/0，1=算力机，0=本地）：
    NODE_COMPUTE   总开关。0 = 下面所有能力强制本地（老部署不用改）
    NODE_RAG       检索层（记忆/档案/图书馆的统一入口）
    NODE_LIBRARY   图书馆（外部语料 / 久远归档）
    NODE_STYLE     说话风格（1=云端 LLM 蒸馏，0=直接用本地样本）
    NODE_TOOL      算力机专属工具（画图/唱歌/变声/语音/视频理解）
    NODE_MEMORY    长期记忆（本地实现本来就在，开关保留给未来）
    NODE_ARCHIVE   档案库（本地 sqlite，开关保留）
    NODE_DRAW      画图（1=node/ComfyUI，0=本地 ComfyUI）
    NODE_COVER     翻唱/变声（1=node，0=本地命令 LOCAL_COVER_CMD）
    NODE_TTS       语音合成（1=node IndexTTS，0=edge-tts / 云端 CosyVoice）
    NODE_VIDEO     视频理解（本地也能跑，开关保留）
    NODE_REFLECT   两天一复盘（1=node qwen2，0=本地 LLM provider）

兼容规则：
  · 某个 `NODE_XXX` 不写（空）→ 继承 `NODE_COMPUTE`；
  · 写了 `NODE_XXX=0` → 即使总开关是 1，这个能力也走本地；
  · `NODE_COMPUTE=0` → 全部强制本地，任何 `NODE_XXX=1` 都不生效。

本文件只读环境变量、不 import 任何重模块，启动期/脚本里都能安全用。
"""
from __future__ import annotations

import os

# cap -> (env key, 中文名, 本地实现说明)
CAPS = {
    "rag":     ("NODE_RAG", "检索", "本地 BM25（记忆 + 档案 + 设定）"),
    "library": ("NODE_LIBRARY", "图书馆", "本地 BM25 + 可选向量索引"),
    "style":   ("NODE_STYLE", "说话风格", "本地 style_vault 样本"),
    "tool":    ("NODE_TOOL", "工具", "只挂本地工具"),
    "memory":  ("NODE_MEMORY", "记忆", "本地 memory_v2 / memdb"),
    "archive": ("NODE_ARCHIVE", "档案", "本地 archive.db"),
    "draw":    ("NODE_DRAW", "画图", "本地 ComfyUI"),
    "cover":   ("NODE_COVER", "翻唱", "本地命令 LOCAL_COVER_CMD"),
    "tts":     ("NODE_TTS", "语音", "edge-tts / 云端 CosyVoice"),
    "video":   ("NODE_VIDEO", "视频理解", "本地抽帧 + 视觉模型"),
    "reflect": ("NODE_REFLECT", "复盘", "本地 LLM provider"),
}

_TRUTHY = ("1", "true", "yes", "on", "node", "算力机", "远程", "y")
_FALSY = ("0", "false", "no", "off", "local", "本地", "l", "n")


def _raw(key: str) -> str:
    return str(os.getenv(key, "") or "").strip().lower()


def _parse(v: str) -> bool | None:
    """1/0/true/false/node/local → bool；空/不认识 → None（继承总开关）。"""
    if not v:
        return None
    if v in _TRUTHY:
        return True
    if v in _FALSY:
        return False
    return None


def master() -> bool:
    """NODE_COMPUTE 总开关。默认 1，保持老部署行为不变。"""
    v = _parse(_raw("NODE_COMPUTE"))
    return True if v is None else v


# 这些能力的「工具入口」受 NODE_TOOL 总开关约束（0 = 工具也走本地）
_TOOL_CAPS = ("draw", "cover", "tts", "video")


def _use_node_raw(cap: str) -> bool:
    spec = CAPS.get(str(cap or ""))
    if not spec:
        return master()
    if not master():
        return False
    v = _parse(_raw(spec[0]))
    return True if v is None else v


def use_node(cap: str) -> bool:
    """这个能力是否走算力机。未知能力按总开关处理（不误伤）。

    `NODE_TOOL=0` 时，画图/翻唱/语音/视频的工具入口也强制本地 ——
    否则会出现「工具注册了本地、执行时又去 node」的错位。
    """
    cap = str(cap or "")
    if cap in _TOOL_CAPS and not _use_node_raw("tool"):
        return False
    return _use_node_raw(cap)


def backend(cap: str) -> str:
    return "node" if use_node(cap) else "local"


def use_node_rag() -> bool:
    """检索入口：RAG 与图书馆都要求走 node 才走 node。"""
    return use_node("rag") and use_node("library")


# ================= 本地实现是否真的可用 =================
def local_ready(cap: str) -> tuple[bool, str]:
    """(可用?, 原因)。给 /自检、deploy_check、工具预检用。"""
    cap = str(cap or "")
    if cap in ("rag", "library", "memory", "archive", "style", "video"):
        return True, ""
    if cap == "reflect":
        try:
            from .providers import resolve
            p = resolve("roleplay")
            if p.get("api_key") and p.get("base_url"):
                return True, ""
            return False, "没配主聊天模型（ROLEPLAY_API_KEY/BASE_URL）"
        except Exception as e:
            return False, f"provider 读取失败：{type(e).__name__}"
    if cap == "draw":
        if os.getenv("LOCAL_COMFY_URL", "").strip():
            return True, ""
        return False, "没配 LOCAL_COMFY_URL（本地 ComfyUI 地址）"
    if cap == "cover":
        if os.getenv("LOCAL_COVER_CMD", "").strip():
            return True, ""
        return False, "没配 LOCAL_COVER_CMD（本地翻唱脚本）"
    if cap == "tts":
        try:
            import edge_tts  # noqa: F401
            return True, ""
        except Exception:
            if os.getenv("LOCAL_TTS_CMD", "").strip():
                return True, ""
            return False, "没装 edge-tts，也没配 LOCAL_TTS_CMD"
    if cap == "tool":
        return True, ""
    return True, ""


def effective(cap: str) -> str:
    """最终实际走哪边：node / local。node 不可用且本地可用 → local。"""
    if not use_node(cap):
        return "local"
    return "node"


def summary() -> list[dict]:
    """给 /自检、deploy_check、日志用。"""
    out = []
    for cap, (key, name, local_desc) in CAPS.items():
        ok, why = local_ready(cap)
        out.append({
            "cap": cap,
            "name": name,
            "env": key,
            "node": use_node(cap),
            "backend": backend(cap),
            "local_ready": ok,
            "local_desc": local_desc,
            "why": why,
        })
    return out


def report_text() -> str:
    """一行一能力，给 /自检 / 启动日志。"""
    lines = [f"▍能力开关（NODE_COMPUTE={1 if master() else 0}）"]
    for row in summary():
        side = "算力机" if row["node"] else "本地"
        # 走 node 时不提示本地未就绪（否则线上日志会被本地配置刷屏）
        extra = ("" if row["node"] or row["local_ready"]
                 else f"｜本地未就绪：{row['why']}")
        lines.append(f"· {row['name']}（{row['env']}）：{side}{extra}")
    return "\n".join(lines)


def env_block() -> str:
    """给部署脚本写进 .env 的一段（可复制）。"""
    lines = [
        "# ===== 能力开关（1=算力机 node，0=本地）=====",
        "NODE_COMPUTE=0",
    ]
    for cap, (key, name, _desc) in CAPS.items():
        lines.append(f"{key}=0          # {name}")
    return "\n".join(lines)
