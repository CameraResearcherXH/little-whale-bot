# services/adapters/nonebot_bridge.py
"""NoneBot 兼容桥。

不是“去 NoneBot”，而是让新 core 能复用现有 NoneBot 事件：
  · 当前线上仍然 RUNTIME_MODE=nonebot；
  · plugins/chat 继续工作；
  · 新 core 只通过这个桥拿 ChatEvent / 回填 TOOL_CTX。

只有 RUNTIME_MODE=portable 时才完全不依赖 NoneBot。
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable

from ..contracts import AdapterCapabilities, ChatEvent, OutgoingMessage
from .onebot11 import OneBot11Adapter, to_message_segments

SendFunc = Callable[[OutgoingMessage], Awaitable[str]]


class NoneBotBridge:
    name = "nonebot"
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
    def event_to_contract(event: Any) -> ChatEvent:
        ev = OneBot11Adapter.from_event(event)
        ev.adapter = "nonebot"
        return ev

    @staticmethod
    def message_segments(message: OutgoingMessage) -> list[dict]:
        return to_message_segments(message)

    @staticmethod
    def set_tool_context(ctx) -> None:
        """把新 ToolContext 的 bot/event 回填给旧工具。"""
        try:
            from .. import llm
            values = {
                "bot": ctx.extras.get("bot"),
                "event": ctx.extras.get("event"),
                "speaker_qq": ctx.speaker_id,
                "speaker_name": ctx.speaker_name,
                "turn_id": ctx.extras.get("turn_id", ""),
                "text": ctx.extras.get("text", ""),
                "addressed": ctx.extras.get("addressed", True),
            }
            clean = {k: v for k, v in values.items() if v is not None}
            if clean:
                llm.TOOL_CTX.update(clean)
        except Exception:
            pass
