# services/adapters/custom_http.py
"""通用 HTTP 聊天桥。

适合 SnowLuma 之外、没有现成 OneBot 适配的消息软件：
  · 对方把入站消息 POST 到 bot 的桥接层；
  · 桥接层转成 ChatEvent；
  · bot 出站时 POST 到 CUSTOM_CHAT_WEBHOOK。

SnowLuma 本身兼容 OneBot v11，直接用 OneBot11Adapter，不需要这个。
"""
from __future__ import annotations

import os
from typing import Any

from ..contracts import (
    AdapterCapabilities,
    ChatEvent,
    DecisionRequest,
    DecisionResponse,
    OutgoingMessage,
    normalize_session_id,
)


class CustomHTTPAdapter:
    name = "custom_http"
    platform = "custom"
    capabilities = AdapterCapabilities(
        text=True, image=True, voice=True, sticker=False,
        quote=True, at=True, history=False, member_name=False, media_download=False,
    )

    def __init__(self, webhook: str = "", token: str = "") -> None:
        self.webhook = (webhook or os.getenv("CUSTOM_CHAT_WEBHOOK", "")).strip()
        self.token = (token or os.getenv("CUSTOM_CHAT_TOKEN", "")).strip()
        self.timeout = float(os.getenv("CUSTOM_CHAT_TIMEOUT", "8") or 8)

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def send(self, message: OutgoingMessage) -> str:
        if not self.webhook:
            return ""
        try:
            import httpx
            headers = {"Content-Type": "application/json"}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            payload = {
                "session_id": message.session_id,
                "segments": message.segments,
                "reply_to": message.reply_to,
                "metadata": message.metadata,
            }
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.post(self.webhook, json=payload, headers=headers)
                r.raise_for_status()
                try:
                    data = r.json()
                except Exception:
                    data = {}
            return str((data or {}).get("message_id") or "")
        except Exception:
            return ""

    async def ask(self, request: DecisionRequest) -> DecisionResponse:
        """同步问一次；桥接层可以在 webhook 里等到用户选择再返回。

        不是所有桥都支持；返回空 selected/text 时，调用方应降级成
        ask_user 的文字选项 + 下一条消息恢复。
        """
        if not self.webhook:
            return DecisionResponse(
                decision_id=request.decision_id,
                session_id=request.session_id,
                text="",
            )
        try:
            import httpx
            headers = {"Content-Type": "application/json"}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            payload = {
                "type": "decision_request",
                "decision_id": request.decision_id,
                "session_id": request.session_id,
                "reply_session_id": request.reply_session_id,
                "question": request.question,
                "kind": request.kind,
                "options": [
                    {"id": o.id, "label": o.label,
                     "description": o.description}
                    for o in request.options
                ],
                "allow_free_text": request.allow_free_text,
                "timeout_sec": request.timeout_sec,
            }
            async with httpx.AsyncClient(timeout=max(3.0, request.timeout_sec + 2)) as c:
                r = await c.post(self.webhook, json=payload, headers=headers)
                r.raise_for_status()
                try:
                    data = r.json()
                except Exception:
                    data = {}
            return DecisionResponse(
                decision_id=request.decision_id,
                session_id=request.session_id,
                user_id=str((data or {}).get("user_id") or ""),
                selected=str((data or {}).get("selected") or ""),
                text=str((data or {}).get("text") or ""),
                message_id=str((data or {}).get("message_id") or ""),
                timestamp=float((data or {}).get("timestamp") or 0),
            )
        except Exception:
            return DecisionResponse(
                decision_id=request.decision_id,
                session_id=request.session_id,
                text="",
            )

    @staticmethod
    def from_payload(data: dict[str, Any]) -> ChatEvent:
        """桥接层入站 JSON -> ChatEvent。

        最小字段：
          platform / chat_type / native_id / message_id / sender / text
        """
        platform = str(data.get("platform") or "custom").strip().lower()
        chat_type = "group" if str(data.get("chat_type")) == "group" else "private"
        native_id = str(data.get("native_id") or data.get("channel_id") or "")
        sender = data.get("sender") if isinstance(data.get("sender"), dict) else {}
        return ChatEvent(
            platform=platform,
            adapter="custom_http",
            event_id=str(data.get("event_id") or data.get("message_id") or ""),
            session_id=str(data.get("session_id") or normalize_session_id(
                platform, chat_type, native_id)),
            chat_type=chat_type,
            message_id=str(data.get("message_id") or ""),
            sender_id=str(sender.get("id") or data.get("user_id") or ""),
            sender_name=str(sender.get("name") or data.get("user_name") or ""),
            text=str(data.get("text") or ""),
            segments=list(data.get("segments") or []),
            reply_to=str(data.get("reply_to") or ""),
            at_ids=[str(x) for x in (data.get("at_ids") or [])],
            timestamp=float(data.get("timestamp") or 0),
            raw=data,
        )
