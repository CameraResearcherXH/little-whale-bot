"""当前消息的锚点提取：引用目标 / 当前正文。

群聊消息经常长这样：
    666 〔引用 小伊吹(0396) 20:30 的消息（只作指代，回复时不要复述原文）：这蛋糕是色素！〕

摘要/意图/主 LLM 都需要知道「这条在回哪句」。只靠 10 条上下文，
小模型很容易把窗口里别的线程当成当前引用；这里做一次确定性提取。
"""
from __future__ import annotations

import re

_QUOTE_PATTERNS = (
    re.compile(r"〔引用.*?）：(.*?)〕", re.S),
    re.compile(r"〔引用.*?：(.*?)〕", re.S),
)


def quote_of(text: str, limit: int = 160) -> str:
    s = str(text or "")
    for rx in _QUOTE_PATTERNS:
        m = rx.search(s)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()[:limit]
    return ""


def quote_candidate(text: str) -> dict:
    """引用候选 + 硬逻辑置信；只给分数，不替主 LLM 做选择。"""
    q = quote_of(text)
    if not q:
        return {"text": "", "score": 0.0, "reason": "no_quote"}
    return {"text": q, "score": 0.90, "reason": "exact_quote"}


def current_body(text: str, limit: int = 400) -> str:
    """去掉〔引用…〕后的当前正文，保留用户真正打的那句。"""
    s = str(text or "")
    for rx in _QUOTE_PATTERNS:
        s = rx.sub("", s)
    return re.sub(r"\s+", " ", s).strip()[:limit]
