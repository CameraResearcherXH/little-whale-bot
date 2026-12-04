# services/agent_flow_shadow.py
"""Agent Flow v4 影子运行。

AGENT_FLOW_MODE=off     默认，完全不跑
AGENT_FLOW_MODE=shadow  只构建 ReplySession + 风格/梗 ContextSlice，记日志，不影响回复
AGENT_FLOW_MODE=on      线上 hybrid：llm.call_llm 外层建 ReplySession 并落 outcome；
                        生成仍走旧链路，等主链路替换完再摘掉 legacy
"""
from __future__ import annotations

import os
import time

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

from .context.meme import build_meme_context
from .context.style import build_style_context
from .contracts import ContextSlice
from .reply_session import ReplySession


def _env(key: str, default: str = "") -> str:
    """os.environ 优先；NoneBot 只把自定义键放进 config，不一定 export。"""
    v = os.getenv(key)
    if v is not None and str(v).strip() != "":
        return str(v)
    try:
        import nonebot
        cfg = nonebot.get_driver().config
        v = getattr(cfg, key.lower(), None)
        if v is not None and str(v).strip() != "":
            return str(v)
    except Exception:
        pass
    return default


def mode() -> str:
    try:
        from core import tuning
        return (tuning.raw("AGENT_FLOW_MODE") or "off").strip().lower()
    except Exception:
        return (_env("AGENT_FLOW_MODE", "off") or "off").strip().lower()


def enabled() -> bool:
    """只有 shadow 需要在这里建快照；on 由 llm.call_llm 外层建 session。"""
    return mode() in ("shadow", "1", "true", "yes")


def maybe_snapshot(
    *,
    key: str,
    text: str,
    persona: str,
    protocol: str,
    history: list[str],
    current_text: str,
    rules: str,
    persona_name: str = "",
    target_qq: str = "",
    target_name: str = "",
    gid: str = "",
    scene: str = "",
    kind: str = "",
    mood_value: float = 0.0,
    style_text: str = "",
) -> dict | None:
    if not enabled():
        return None
    t0 = time.monotonic()
    s = ReplySession(
        session_id=str(key or ""),
        chat_type="group" if str(key).startswith("group") else "private",
        target_qq=str(target_qq or ""),
        target_name=str(target_name or ""),
        persona=str(persona or ""),
        protocol=str(protocol or ""),
        session_env=f"群号：{gid}" if gid else "",
        history=[str(x) for x in (history or [])][-12:],
        current_text=str(current_text or text or ""),
        rules=str(rules or ""),
    )
    if str(style_text or "").strip():
        # prompt_builder 已经检索过一遍；影子直接复用，避免同一轮再查一次。
        s.add_context(ContextSlice(
            key="style", text=str(style_text), priority=60,
            source="prompt_builder", confidence=0.6))
    else:
        s.add_context(build_style_context(
            scene=scene, persona=persona_name or "", gid=gid,
            mood=float(mood_value or 0.0), query=text, limit=3))
    s.add_context(build_meme_context(text, kind=kind))
    s.start()
    data = {
        "mode": mode(),
        "reply_session_id": s.id,
        "state": s.state,
        "n_messages": len(s.messages),
        "prompt_chars": sum(len(str(m.get("content") or "")) for m in s.messages),
        "context_keys": sorted(s.context.keys()),
        "style_chars": len((s.context.get("style").text if s.context.get("style") else "")),
        "meme_chars": len((s.context.get("meme").text if s.context.get("meme") else "")),
        "style_src": "reuse" if str(style_text or "").strip() else "query",
        "ms": round((time.monotonic() - t0) * 1000, 1),
    }
    logger.info(
        f"[AGENT-FLOW] {key} shadow：{data['n_messages']} msgs / "
        f"{data['prompt_chars']} 字 / ctx={','.join(data['context_keys']) or '无'} / "
        f"style={data['style_src']} / {data['ms']}ms")
    return data
