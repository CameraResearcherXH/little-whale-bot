# services/tooling/scanner.py
"""插件目录扫描入口。"""
from __future__ import annotations

from pathlib import Path

from ..contracts import ToolManifest
from .manifest import scan as _scan
from .registry import ToolRegistry


def scan(root: str | Path = "plugins/third") -> list[ToolManifest]:
    return _scan(root)


def sync(registry: ToolRegistry, root: str | Path = "plugins/third") -> dict:
    return registry.load_dir(root)
