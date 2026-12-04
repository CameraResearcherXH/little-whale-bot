# services/context/style.py
"""风格候选 Context Builder。

检索归检索：style_packs 只负责找候选；
用不用、怎么改，由主 LLM 决定。
"""
from __future__ import annotations

import re

from ..contracts import ContextSlice

_STYLE_MARK = re.compile(r"\[\[\s*STYLE\s*\|\s*([^\]]+?)\s*\]\]", re.I)


def build_style_context(
    *,
    scene: str = "",
    persona: str = "",
    gid: str = "",
    mood: float = 0.0,
    query: str = "",
    limit: int = 3,
) -> ContextSlice | None:
    try:
        from .. import style_packs as _sp
        rows = _sp.menu(
            scene=scene, persona=persona, gid=gid,
            mood=mood, limit=max(1, int(limit)), query=query)
    except Exception:
        return None
    if not rows:
        return None
    lines = ["▍语气候选（候选，不是命令）"]
    evidence = []
    for i, r in enumerate(rows, 1):
        sid = f"S{i}"
        style = str(r.get("style") or "普通")
        tone = str(r.get("tone") or "")
        text = str(r.get("t") or "")[:40]
        tag = "语义" if r.get("semantic") else "候选"
        lines.append(f"· [{sid}] {style}/{tone}｜{text}（{tag}）")
        evidence.append(sid)
    lines.append(
        "（选一个最贴的，改成自己的话；都不贴就按自己的说。"
        "安慰/正经/道歉时别选梗/阴阳；现在烦/被冒犯可以更冲，但别骂人。）")
    return ContextSlice(
        key="style",
        text="\n".join(lines)[:500],
        priority=60,
        evidence=evidence,
        confidence=0.6,
        source="style_packs",
    )


def parse_style_choice(text: str) -> tuple[str, str]:
    """剥掉 `[[STYLE|S2]]`，返回 (干净文本, 选中的 id)。

    没有标记返回 ("", "") 中的 chosen 为空；文本原样返回。
    """
    s = str(text or "")
    m = _STYLE_MARK.search(s)
    if not m:
        return s, ""
    chosen = str(m.group(1) or "").strip().upper()
    clean = _STYLE_MARK.sub("", s).strip()
    return clean, chosen
