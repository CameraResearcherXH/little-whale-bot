# services/rag_query.py
"""给 RAG / 图书馆的**短关键词**（2026-12-03，用户定稿）。

用户原话：
  「我们上下文满是大多数给 llm api 用的……给 rag 检索用是更精简的关键字内容啊。
    大不了让角色扮演总结一下，认为怎么总结后给 RAG 的 qwen 做关键词管线
    可以得到优质内容。肯定不能原 prompt 给 qwen 啊，那都 16k 上下文了。」

所以这里只做一件事：把「当前这句 + 总结 + 意图层给的 queries」压成
≤60 字的检索词。绝不把整份 prompt / 标签 / 人设塞给 RAG。

优先级：
  ① 意图层 `queries`（已经是短词）→ 直接用；
  ② 总结（≤24 字）→ 直接用；
  ③ 原文：去标签/URL/引号 → 按标点切 → 去停用词 → 取前几段。
"""
from __future__ import annotations

import re

from core import tuning

MAX = max(20, tuning.i("RAG_QUERY_MAX_CHARS"))

_TAG_RE = re.compile(r"(\[[^\]]{1,30}\]|【[^】]{1,30}】|（[^）]{1,30}）)")
_URL_RE = re.compile(r"https?://\S+")
_AT_RE = re.compile(r"@\S{1,20}")
_SPLIT_RE = re.compile(r"[。！？!?；;，,\n\r]+")

# ⚠️ 必须是「多字词 + 安全单字」，不能把「不」这类否定词删掉：
#    2026-12-03 实测「不想做事」被删成「想做事」，语义直接反了。
_STOP = (
    "的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯",
    "你", "我", "他", "她", "它", "还",
    "我们", "你们", "他们", "她们", "它们", "这个", "那个", "哪个",
    "什么", "怎么", "为什么", "可以", "一个", "然后", "因为", "所以",
    "但是", "不过", "就是", "现在", "刚刚", "帮我", "一下", "有点",
    "觉得", "真的", "其实", "我的", "你的", "他的", "她的",
    # 总结里的“元话术”：不是检索目标
    "在问", "问对方", "是否", "记得", "上次", "提到", "并说", "对方", "自己", "说",
)


def _clean(s: str) -> str:
    s = _URL_RE.sub(" ", str(s or ""))
    s = _TAG_RE.sub(" ", s)
    s = _AT_RE.sub(" ", s)
    s = s.replace("[[", " ").replace("]]", " ")
    s = s.replace("▍", " ")
    return " ".join(s.split()).strip()


def _clip(s: str, n: int = 0) -> str:
    s = " ".join(str(s or "").split()).strip(" ，,、~")
    return s[: max(1, int(n or MAX))].strip()


def _keywords(s: str) -> str:
    """切句 + 去停用词，留短词。"""
    parts = []
    for c in _SPLIT_RE.split(_clean(s)):
        c = _clip(c, 24)
        if len(c) < 2:
            continue
        for w in _STOP:
            c = c.replace(w, " ")
        c = " ".join(c.split()).strip()
        if len(c) >= 2:
            parts.append(c)
    return " ".join(dict.fromkeys(parts))


def compact(text: str, summary: str = "", hints=None,
            max_chars: int = 0) -> str:
    """当前消息 → 给 RAG 的短检索词。"""
    n = max(10, int(max_chars or MAX))

    # ① 意图层已经给了短词：优先，别自己再切
    if isinstance(hints, dict):
        for k in ("memory", "library", "web"):
            v = _clip(hints.get(k), n)
            if v:
                return v

    # ② 总结：先当“压缩后的句子”，再切词；不直接整句丢给 RAG
    sm = _clip(summary, n)
    if sm:
        kw = _keywords(sm)
        if kw:
            return _clip(kw, n)

    # ③ 原文：切句 + 去停用词
    out = _keywords(text)
    if out:
        return _clip(out, n)
    return sm or _clip(_clean(text), n)
