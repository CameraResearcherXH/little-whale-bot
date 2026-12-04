# services/backends
"""Node / Local 计算后端。"""
from .base import get_backend, get_healthy_backend, local_backend, node_backend, reset
from .local import LocalBackend
from .node import NodeBackend

__all__ = [
    "NodeBackend", "LocalBackend",
    "get_backend", "get_healthy_backend",
    "node_backend", "local_backend", "reset",
]
