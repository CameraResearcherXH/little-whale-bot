"""工具返回值的硬截断。

原则：
  · 模型需要的是 summary / 少量 data / evidence，不是整个网页或数据库；
  · 任何第三方 handler 都可能返回超大 dict/list，必须在进 ReplySession /
    outcome 之前截断，否则一条工具结果就能把下一轮 prompt 撑爆；
  · 截断要保留结构（dict/list 仍是 dict/list），并明确标记 truncated。
"""
from __future__ import annotations

import json
from typing import Any

from ..contracts import ToolResult

MAX_DEPTH = 4
MAX_ITEMS = 40
MAX_STR = 2000
MAX_EVIDENCE = 20
MAX_EVIDENCE_CHARS = 300
MAX_DATA_BYTES = 8000


def trim(value: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return "[truncated:depth]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > MAX_STR:
            return value[:MAX_STR] + "…[truncated]"
        return value
    if isinstance(value, (bytes, bytearray)):
        return f"[bytes:{len(value)}]"
    if isinstance(value, dict):
        out = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_ITEMS:
                out["_truncated_keys"] = len(value) - MAX_ITEMS
                break
            out[str(k)[:80]] = trim(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        out = [trim(x, depth + 1) for x in seq[:MAX_ITEMS]]
        if len(seq) > MAX_ITEMS:
            out.append(f"…[truncated:{len(seq) - MAX_ITEMS}]")
        return out
    return trim(str(value), depth + 1)


def trim_data(data: Any) -> dict:
    if not isinstance(data, dict):
        data = {"value": data}
    cleaned = trim(data)
    if not isinstance(cleaned, dict):
        cleaned = {"value": cleaned}
    try:
        raw = json.dumps(cleaned, ensure_ascii=False)
    except Exception:
        raw = str(cleaned)
    if len(raw.encode("utf-8")) > MAX_DATA_BYTES:
        return {
            "truncated": True,
            "preview": raw[:MAX_DATA_BYTES],
            "note": f"原 data 超过 {MAX_DATA_BYTES} 字节，已截断",
        }
    return cleaned


def trim_result(result: ToolResult) -> ToolResult:
    """原地裁剪 ToolResult，返回同一个对象，方便链式调用。"""
    result.summary = str(result.summary or "")[:MAX_STR]
    result.data = trim_data(result.data)
    result.evidence = [
        str(x)[:MAX_EVIDENCE_CHARS] for x in (result.evidence or [])[:MAX_EVIDENCE]
    ]
    result.error = str(result.error or "")[:MAX_STR]
    result.artifact_id = str(result.artifact_id or "")[:200]
    return result
