# services/adapters/onebot11.py
"""OneBot11 / NapCat 适配器。

只做两件事：
  · 把 NoneBot 的 MessageEvent 归一化成 ChatEvent；
  · 把 OutgoingMessage 的 segments 转成平台消息段。

不直接依赖 nonebot 的 import；发送函数由 bot 侧注入，方便测试。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from ..contracts import (
    AdapterCapabilities,
    ChatEvent,
    OutgoingMessage,
    normalize_session_id,
)

SendFunc = Callable[[OutgoingMessage], Awaitable[str]]


class OneBot11Adapter:
    name = "onebot11"
    platform = "qq"
    capabilities = AdapterCapabilities(
        text=True, image=True, voice=True, sticker=True,
        quote=True, at=True, history=True, member_name=True, media_download=True,
    )

    def __init__(self, send_func: SendFunc | None = None) -> None:
        self._send_func = send_func

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def send(self, message: OutgoingMessage) -> str:
        if self._send_func is None:
            return ""
        return await self._send_func(message)

    @staticmethod
    def from_event(event: Any) -> ChatEvent:
        gid = str(getattr(event, "group_id", "") or "")
        uid = str(getattr(event, "user_id", "") or "")
        chat_type = "group" if gid else "private"
        native_id = gid or uid
        sender = getattr(event, "sender", None)
        sender_name = str(
            getattr(sender, "card", "")
            or getattr(sender, "nickname", "")
            or uid
        )
        segments = _segments_of(event)
        at_ids = [
            str((s.get("data") or {}).get("qq") or "")
            for s in segments
            if s.get("type") == "at"
        ]
        at_ids = [x for x in at_ids if x]
        reply_to = _reply_id(event, segments)
        text = _plain_text(event)
        return ChatEvent(
            platform="qq",
            adapter="onebot11",
            event_id=str(getattr(event, "message_id", "") or ""),
            session_id=normalize_session_id("qq", chat_type, native_id),
            chat_type=chat_type,
            message_id=str(getattr(event, "message_id", "") or ""),
            sender_id=uid,
            sender_name=sender_name,
            text=text,
            segments=segments,
            reply_to=reply_to,
            at_ids=at_ids,
            timestamp=float(getattr(event, "time", 0) or 0),
            raw=event,
        )


def _segments_of(event: Any) -> list[dict]:
    try:
        msg = event.get_message()
    except Exception:
        return []
    out = []
    try:
        for seg in msg:
            out.append({
                "type": str(getattr(seg, "type", "") or ""),
                "data": dict(getattr(seg, "data", {}) or {}),
            })
    except Exception:
        return []
    return out


def _plain_text(event: Any) -> str:
    try:
        t = event.get_plaintext()
        if t:
            return str(t)
    except Exception:
        pass
    try:
        return str(event.get_message())
    except Exception:
        return ""


def _reply_id(event: Any, segments: list[dict]) -> str:
    for s in segments:
        if s.get("type") == "reply":
            v = str((s.get("data") or {}).get("id") or "")
            if v:
                return v
    reply = getattr(event, "reply", None)
    if reply is not None:
        return str(getattr(reply, "message_id", "") or "")
    return ""


def to_message_segments(message: OutgoingMessage) -> list[dict]:
    """OutgoingMessage -> OneBot11 消息段列表。

    真正的 MessageSegment 构造由发送侧做；这里只给中立 dict。
    """
    out = []
    if message.reply_to:
        out.append({"type": "reply", "data": {"id": str(message.reply_to)}})
    for seg in message.segments or []:
        if not isinstance(seg, dict):
            continue
        t = str(seg.get("type") or "")
        d = seg.get("data") if isinstance(seg.get("data"), dict) else {}
        if not t:
            continue
        out.append({"type": t, "data": dict(d)})
    return out
