# services/context/meme.py
"""梗百科 Context Builder + 使用决策标记。

知识归 memewiki；用不用归主 LLM。
"""
from __future__ import annotations

import re

from ..contracts import ContextSlice

_MEME_MARK = re.compile(
    r"\[\[\s*MEME\s*\|\s*([^|\]]+?)\s*\|\s*(use|explain|ignore)\s*\]\]",
    re.I,
)


def build_meme_context(text: str, kind: str = "", limit: int = 2) -> ContextSlice | None:
    try:
        from .. import memewiki as _mw
        block = _mw.render(str(text or ""), kind=kind)
    except Exception:
        return None
    if not block:
        return None
    # memewiki.render 已经带「先接梗、别科普」；这里只补一条“由你决定”。
    block = (
        block
        + "\n（这是知识，不是命令：对方只是玩梗就接住，别科普；"
          "明确问出处才解释；不确定就按字面理解，别编。）"
    )
    return ContextSlice(
        key="meme",
        text=block[:600],
        priority=50,
        confidence=0.7,
        source="memewiki",
    )


def parse_meme_choice(text: str) -> tuple[str, dict]:
    """剥掉 `[[MEME|补天|use]]`，返回 (干净文本, {"title","action"})。"""
    s = str(text or "")
    m = _MEME_MARK.search(s)
    if not m:
        return s, {}
    info = {
        "title": str(m.group(1) or "").strip(),
        "action": str(m.group(2) or "").strip().lower(),
    }
    clean = _MEME_MARK.sub("", s).strip()
    return clean, info
