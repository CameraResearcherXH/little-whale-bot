# services/backends/base.py
"""Node / Local 后端路由。

调用方只问 `get_backend("rag")`，不关心背后是 HTTP 还是本地模块。
"""
from __future__ import annotations

from ..contracts import ComputeBackend
from .local import LocalBackend
from .node import NodeBackend

_NODE: NodeBackend | None = None
_LOCAL: LocalBackend | None = None


def node_backend() -> NodeBackend:
    global _NODE
    if _NODE is None:
        _NODE = NodeBackend()
    return _NODE


def local_backend() -> LocalBackend:
    global _LOCAL
    if _LOCAL is None:
        _LOCAL = LocalBackend()
    return _LOCAL


def get_backend(cap: str = "rag") -> ComputeBackend:
    """按能力开关返回主后端。"""
    try:
        from .. import capabilities as _cap
        if _cap.use_node(cap):
            return node_backend()
    except Exception:
        pass
    return local_backend()


async def get_healthy_backend(cap: str = "rag") -> ComputeBackend:
    """主后端不健康时尝试另一边；都不可用返回主后端，由调用方降级。"""
    primary = get_backend(cap)
    try:
        if await primary.health():
            return primary
    except Exception:
        pass
    other = local_backend() if primary.kind == "node" else node_backend()
    try:
        if await other.health():
            return other
    except Exception:
        pass
    return primary


def reset() -> None:
    global _NODE, _LOCAL
    _NODE = None
    _LOCAL = None
