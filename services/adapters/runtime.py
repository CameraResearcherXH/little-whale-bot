# services/adapters/runtime.py
"""运行模式选择。

RUNTIME_MODE=nonebot   默认，现有部署；plugins/chat 照常工作
RUNTIME_MODE=portable  新 core，不依赖 NoneBot；走 CustomHTTPAdapter
"""
from __future__ import annotations

import os

from ..contracts import ChatAdapter
from .custom_http import CustomHTTPAdapter
from .nonebot_bridge import NoneBotBridge


def runtime_mode() -> str:
    v = os.getenv("RUNTIME_MODE")
    if v is None or not str(v).strip():
        try:
            import nonebot
            v = getattr(nonebot.get_driver().config, "runtime_mode", None)
        except Exception:
            v = None
    return (str(v) if v is not None and str(v).strip() else "nonebot").strip().lower()


def build_adapter(send_func=None) -> ChatAdapter:
    if runtime_mode() in ("portable", "custom", "http"):
        return CustomHTTPAdapter()
    return NoneBotBridge(send_func=send_func)
