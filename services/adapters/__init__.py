# services/adapters
"""聊天平台适配器。

核心流程只依赖 services.contracts.ChatEvent / OutgoingMessage；
具体平台（OneBot11 / SnowLuma / 自定义 HTTP）放在这里。
"""
from .base import AdapterRegistry, registry
from .custom_http import CustomHTTPAdapter
from .nonebot_bridge import NoneBotBridge
from .onebot11 import OneBot11Adapter
from .runtime import build_adapter, runtime_mode

__all__ = [
    "AdapterRegistry", "registry",
    "OneBot11Adapter", "CustomHTTPAdapter", "NoneBotBridge",
    "build_adapter", "runtime_mode",
]
