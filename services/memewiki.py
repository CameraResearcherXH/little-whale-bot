# services/memewiki.py
"""本地梗百科（cnmeme.wiki / dsh-memewiki 词库，2026-12-03 用户）。

用户原话：
  「意图理解层要会查字典……每次把名词扫梗检测看看，避免被梗拖入非正确理解。
   偷偷盖个管线建立个本地库存这个梗百科。」

设计：
  · 只读 SQLite，零模型、零网络；查不到就不注入，宁漏不硬塞；
  · 先按标点切词，再查「精确 / 别名 / 前缀 / 反向包含 / 短词包含」；
  · 命中只给 1~2 条，先给「怎么接」，再给「出处与含义」；
  · 带成人标签的词条默认跳过（不进聊天上下文）；
  · 运行时**不联网**；更新词库走 `scripts/sync_memewiki.py`。

词库来源：thawline/dsh-memewiki（MIT），data/memes.db 6792 条，
2026-11-05 构建；正文版权归 cnmeme.wiki 与原作者。
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
from pathlib import Path

from core import tuning

DB_PATH = Path(os.getenv("MEMEWIKI_DB", "data/memewiki/memes.db"))
ENABLED = bool(tuning.i("MEMEWIKI_ENABLED"))
MAX_ITEMS = max(1, tuning.i("MEMEWIKI_MAX_ITEMS"))
MAX_USAGE = max(80, tuning.i("MEMEWIKI_MAX_USAGE"))
MAX_SUMMARY = max(60, tuning.i("MEMEWIKI_MAX_SUMMARY"))

# 这些标签的词条不往聊天上下文里塞：梗库里有成人/猎奇条目，默认不碰。
_BLOCK_TAGS = ("成人", "R18", "r18", "色情", "淫梦", "食雪", "会员制")

_URL_RE = re.compile(r"https?://\S+")
_TAG_RE = re.compile(r"(\[[^\]\n]{1,40}\]|【[^】\n]{1,40}】|（[^）\n]{1,40}）)")
_AT_RE = re.compile(r"@\S{1,24}")
_SPLIT_RE = re.compile(r"[。！？!?；;，,\n\r、\s~～|/]+")
_WAKE = ("小鲸鱼", "大鲸鱼", "大肥鲸", "小肥鲸", "大肥鱼", "奶鱼", "鲸鱼")
_QUESTION_RE = re.compile(r"(什么梗|啥梗|什么来头|什么出处|什么意思|啥意思|怎么用|怎么接|怎么玩)")
# 这些短词做前缀会大量误命中（「不是」→「不是商单」、「没事」→「没事哒」）
_PREFIX_STOP = {
    "不是", "没事", "没有", "这个", "那个", "什么", "怎么", "可以", "就是",
    "真的", "一个", "现在", "还是", "但是", "因为", "所以", "如果", "然后",
    "我们", "你们", "他们", "今天", "明天", "昨天", "时候", "东西", "感觉",
}
_UNKNOWN_STOP = _PREFIX_STOP | {
    "准备", "开始", "需要", "可能", "应该", "知道", "看到", "觉得",
    "昨晚", "今晚", "刚才", "马上", "一起", "有点", "不是", "没有",
}

_conn = None
_failed = False
_lock = threading.Lock()

# 只给候选排序/日志用；不是概率，别写成“90% 正确”。
_MATCH_SCORE = {
    "exact": 1.0,
    "alias": 0.9,
    "prefix": 0.7,
    "reverse": 0.5,
    "contains": 0.3,
}


def _connect():
    global _conn, _failed
    if _conn is not None:
        return _conn
    if _failed:
        return None
    try:
        if not DB_PATH.exists():
            _failed = True
            return None
        _conn = sqlite3.connect(
            f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
    except Exception:
        _failed = True
        _conn = None
    return _conn


def _clean(text: str) -> str:
    t = str(text or "")
    t = _URL_RE.sub(" ", t)
    t = _TAG_RE.sub(" ", t)
    t = _AT_RE.sub(" ", t)
    t = t.replace("[[", " ").replace("]]", " ")
    for w in _WAKE:
        if t.startswith(w):
            t = t[len(w):].lstrip("，,。.！!？?:： ")
            break
    return " ".join(t.split()).strip()


def _chunks(text: str):
    for c in _SPLIT_RE.split(_clean(text)):
        c = c.strip(" \t\"'“”‘’「」『』()（）[]【】")
        # QQ 号/长数字不是梗；「873832532」里包含「325」会误命中
        if re.fullmatch(r"\d{5,}", c):
            continue
        if 2 <= len(c) <= 24:
            yield c


def _blocked(row) -> bool:
    tags = str(row["tags"] or "")
    return any(x in tags for x in _BLOCK_TAGS)


def _lookup(term: str):
    """查一个词；返回 (Row, 匹配类型) 或 (None, "")。"""
    q = str(term or "").strip()
    if not q:
        return None, ""
    conn = _connect()
    if conn is None:
        return None, ""
    low = q.lower()
    try:
        with _lock:
            row = conn.execute(
                "SELECT * FROM memes WHERE lower(title)=? LIMIT 1", (low,)
            ).fetchone()
            if row:
                return row, "exact"
            # 别名整项精确：aliases 是逗号分隔
            row = conn.execute(
                "SELECT * FROM memes WHERE aliases IS NOT NULL "
                "AND instr(',' || lower(aliases) || ',', ',' || ? || ',') > 0 "
                "LIMIT 1", (low,)
            ).fetchone()
            if row:
                return row, "alias"
            # 前缀：「48」→「48上单」；常见短词不做前缀，避免「不是」→「不是商单」
            if q not in _PREFIX_STOP:
                row = conn.execute(
                    "SELECT * FROM memes WHERE lower(substr(title,1,?))=? "
                    "ORDER BY length(title) ASC LIMIT 1", (len(q), low)
                ).fetchone()
                if row:
                    return row, "prefix"
            # 反向包含：问句里包含完整标题，取最长
            row = conn.execute(
                "SELECT * FROM memes WHERE length(title)>=2 "
                "AND instr(lower(?), lower(title))>0 "
                "ORDER BY length(title) DESC LIMIT 1", (q,)
            ).fetchone()
            if row:
                return row, "reverse"
            # 短着问：标题里包含查询词；中文至少 3 字，纯字母数字 2 字放宽
            if len(q) >= 3 or (len(q) >= 2 and re.fullmatch(r"[0-9a-z]+", low)):
                row = conn.execute(
                    "SELECT * FROM memes WHERE instr(lower(title), ?)>0 "
                    "ORDER BY length(title) ASC LIMIT 1", (low,)
                ).fetchone()
                if row:
                    return row, "contains"
    except Exception:
        return None, ""
    return None, ""


def lookup(term: str):
    """查一个词；返回 sqlite Row 或 None。"""
    return _lookup(term)[0]


def scan(text: str, kind: str = "", limit: int = 0):
    """扫一句话里的梗/黑话，返回 [{title, tags, usage, summary, ...}]。"""
    if not ENABLED:
        return []
    out, seen = [], set()
    meme_q = bool(_QUESTION_RE.search(str(text or "")))
    for c in _chunks(text):
        row, how = _lookup(c)
        if not row:
            continue
        title = str(row["title"] or "")
        if not title or title in seen or _blocked(row):
            continue
        # 「标题包含查询词」误命中最多（「不行啊」→「你行不行啊细狗」），
        # 只在明确问梗/意图层判梗时启用。
        if how == "contains" and str(kind or "") != "meme" and not meme_q:
            continue
        # 两字标题只在「整词就是它 / 意图层判梗 / 明确问梗」时注入。
        # 否则「嘉豪今天……」里的真人名会被当成梗，反而带偏。
        if (how in ("reverse", "contains") and len(title) < 3
                and str(kind or "") != "meme" and not meme_q):
            continue
        seen.add(title)
        _item = dict(row)
        _item["match"] = how
        _item["match_score"] = _MATCH_SCORE.get(how, 0.0)
        out.append(_item)
        if len(out) >= max(1, int(limit or MAX_ITEMS)):
            break
    return out


def _clip(s, n: int) -> str:
    t = " ".join(str(s or "").split()).strip()
    return t[:n] + ("…" if len(t) > n else "")


def _unknown(text: str, hits) -> list:
    titles = [str(h.get("title") or "") for h in hits]
    out = []
    for c in _chunks(text):
        if any(t and t in c for t in titles):
            continue
        if len(c) < 2 or len(c) > 4 or c in _UNKNOWN_STOP:
            continue
        if c not in out:
            out.append(c)
        if len(out) >= 3:
            break
    # 「豪拳是什么梗」：整句太长，切不出短词；取问句前的词头
    m = _QUESTION_RE.search(str(text or ""))
    if m:
        head = str(text or "")[:m.start()].strip(" ，,。.！!？?：:是")
        head = re.sub(r"(这个|那个|这|那)(个)?梗?$", "", head).strip()
        if 2 <= len(head) <= 12 and head not in _UNKNOWN_STOP and head not in out:
            out.append(head)
    return out[:3]


def render(text: str, kind: str = "") -> str:
    """给 prompt 的紧凑块；没命中返回空串。"""
    if not ENABLED:
        return ""
    hits = scan(text, kind=kind)
    if not hits:
        # 只有「像几个短梗词并列」或「明确问 X 是什么梗」时才提示；
        # 单个「不是/没事」不提示，避免正常聊天被塞一句「没查到」。
        if str(kind or "") == "meme" or _QUESTION_RE.search(str(text or "")):
            unk = _unknown(text, hits)
            if len(unk) >= 2 or (_QUESTION_RE.search(str(text or "")) and unk):
                return ("[梗百科·本地] 没查到：" + "、".join(unk)
                        + "。按字面/上下文理解，别硬套成常见词，也别编出处。")
        return ""
    lines = ["[梗百科·本地] 先接梗、别科普；对方明确问出处才解释一两句。"]
    for r in hits:
        title = str(r.get("title") or "")
        tags = _clip(r.get("tags"), 80)
        usage = _clip(r.get("usage"), MAX_USAGE)
        summary = _clip(r.get("summary") or r.get("origin"), MAX_SUMMARY)
        lines.append(f"· 「{title}」" + (f"｜标签：{tags}" if tags else ""))
        if usage:
            lines.append(f"  怎么接：{usage}")
        if summary:
            lines.append(f"  含义：{summary}")
    return "\n".join(lines)


def stats() -> dict:
    conn = _connect()
    if conn is None:
        return {"ok": False, "path": str(DB_PATH)}
    try:
        with _lock:
            n = conn.execute("SELECT count(*) FROM memes").fetchone()[0]
            meta = dict(conn.execute("SELECT key,value FROM meta").fetchall())
        return {"ok": True, "path": str(DB_PATH), "count": int(n), "meta": meta}
    except Exception as e:
        return {"ok": False, "path": str(DB_PATH), "error": str(e)}
