# services/adapters/base.py
"""适配器注册表：按 session_id / platform 路由到具体聊天平台。

这层不 import nonebot / httpx，方便单测和独立适配器。
"""
from __future__ import annotations

from ..contracts import ChatAdapter, ChatEvent, OutgoingMessage, split_session_id


class AdapterRegistry:
    def __init__(self) -> None:
        self._items: dict[str, ChatAdapter] = {}

    def register(self, adapter: ChatAdapter, *, replace: bool = False) -> None:
        name = str(getattr(adapter, "name", "") or "").strip()
        if not name:
            raise ValueError("adapter.name 不能为空")
        if name in self._items and not replace:
            raise ValueError(f"adapter 已注册：{name}")
        self._items[name] = adapter

    def unregister(self, name: str) -> None:
        self._items.pop(str(name or ""), None)

    def get(self, name: str) -> ChatAdapter | None:
        return self._items.get(str(name or ""))

    def all(self) -> list[ChatAdapter]:
        return list(self._items.values())

    def route(self, session_id: str) -> ChatAdapter | None:
        """按 session_id 选 adapter。

        QQ: group_123 / private_456 -> onebot11
        其他: snowluma:group:123    -> snowluma
        """
        platform, _chat_type, _native = split_session_id(session_id)
        for a in self._items.values():
            if str(getattr(a, "platform", "") or "").lower() == platform:
                return a
        if platform in ("qq", "onebot", "onebot11", "napcat"):
            return self._items.get("onebot11")
        # 通用 HTTP 桥可以接任意 platform
        return self._items.get("custom_http")


registry = AdapterRegistry()


def adapter_for(session_id: str) -> ChatAdapter | None:
    return registry.route(session_id)


def normalize_event(adapter: ChatAdapter, event: ChatEvent) -> ChatEvent:
    """预留：适配器可以在入站时统一补 platform/adapter 字段。"""
    if not event.platform:
        event.platform = str(getattr(adapter, "platform", "") or "")
    if not event.adapter:
        event.adapter = str(getattr(adapter, "name", "") or "")
    return event


async def send(session_id: str, message: OutgoingMessage) -> str:
    """按 session 路由发送；没有 adapter 时返回空串，不抛。"""
    a = adapter_for(session_id)
    if a is None:
        return ""
    return await a.send(message)
