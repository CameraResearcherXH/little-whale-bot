"""Context Builder：把记忆/心情/档案/风格统一成 ContextSlice。

以前这些块散在 plugins/chat 和 prompt_builder 里；portable 入口要复用
同一份记忆/心情/人格，不能再复制一遍。这里只做「适配」：

  prompt_builder.build_packet(...)  ->  {块名: 文本}
  build_context(...)                ->  [ContextSlice, ...]

不直接调主模型，也不改 ReplySession。
"""
from __future__ import annotations

import logging
from typing import Any

from ..contracts import ContextSlice

logger = logging.getLogger(__name__)

# 注入顺序：越靠前越靠近人格/规则；数值越小越先拼。
_PRIORITY = {
    "profiles": 10,
    "bond": 20,
    "memory": 30,
    "memory_index": 30,
    "library": 40,
    "lore": 45,
    "mood": 50,
    "style": 60,
    "style_cand": 60,
    "tone": 65,
    "tone_think": 65,
    "scene": 70,
    "atmosphere": 75,
}


def _slice(key: str, text: Any) -> ContextSlice | None:
    body = str(text or "").strip()
    if not body:
        return None
    return ContextSlice(
        key=str(key),
        text=body,
        priority=int(_PRIORITY.get(str(key), 80)),
        source="prompt_builder",
        confidence=0.7,
    )


def build_context(
    *,
    session_key: str,
    text: str,
    speaker_qq: str = "",
    speaker_name: str = "",
    addressed: bool = True,
    gid: str = "",
    record: bool = True,
    long_doc: bool = False,
    hits: list | None = None,
    style_text: str = "",
) -> list[ContextSlice]:
    """同步构建上下文；失败时返回空列表，不让入口整条挂掉。"""
    try:
        from .. import prompt_builder
        packet = prompt_builder.build_packet(
            session_key=str(session_key or ""),
            user_text=str(text or ""),
            speaker_qq=str(speaker_qq or ""),
            speaker_name=str(speaker_name or ""),
            gid=str(gid or ""),
            addressed=bool(addressed),
            record=bool(record),
            long_doc=bool(long_doc),
            hits=hits,
            scan_text=str(text or ""),
        )
    except Exception as e:
        logger.warning(f"[CTX] build_packet 失败：{type(e).__name__}: {e}")
        return []

    if not isinstance(packet, dict):
        return []
    packet.pop("_meta", None)
    out: list[ContextSlice] = []
    for key, val in packet.items():
        item = _slice(str(key), val)
        if item is not None:
            out.append(item)
    # prompt_builder 已经检索过 style；外部传进来时覆盖，避免同轮重复检索。
    if str(style_text or "").strip():
        item = _slice("style", style_text)
        if item is not None:
            out = [x for x in out if x.key != "style_cand"]
            out.append(item)
    out.sort(key=lambda x: (x.priority, x.key))
    return out


def build_persona(session_key: str) -> tuple[str, str]:
    """共用 services.persona 的当前人格；失败时返回空串，由调用方兜底。"""
    try:
        from .. import persona
        return persona.persona_for(str(session_key or ""))
    except Exception as e:
        logger.warning(f"[CTX] persona 失败：{type(e).__name__}: {e}")
        return "", ""


def build_context_text(**kwargs) -> str:
    return "\n\n".join(x.text for x in build_context(**kwargs)).strip()
