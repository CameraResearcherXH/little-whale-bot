# services/local_rag.py
"""本地检索层：没有算力机 / 明确 `NODE_RAG=0` 时，用本地库回答「以前的事」。

数据来源（全部已经在本机，不需要 node）：
  ① memory_v2  —— 长期记忆（BM25 + 遗忘曲线 + 情绪刻痕），近 30 天的主力
  ② archive    —— 档案库 sqlite（30 天以前），`archive.db`
  ③ lorebook   —— 群里聊到才生效的设定/梗（关键词触发）
  ④ 可选向量索引 —— `scripts/local_rag_index.py` 用 Ollama embedding 建的
                    `data/local_rag/index.json`（`LOCAL_RAG_VECTOR=1` 才用）

设计原则：
  · 永远不抛异常：任何一路失败都只是少几条事实；
  · 返回结构跟 agent_client.recall 完全一致，调用方无感；
  · 不调用任何云端模型 —— 纯本地 BM25，零 API 成本。

配置：
  LOCAL_RAG_TOP=4            最多回几条事实
  LOCAL_RAG_VECTOR=0         1 = 叠加向量检索（需要先跑索引脚本）
  LOCAL_EMBED_MODEL=bge-m3   Ollama 里的 embedding 模型名
  LOCAL_EMBED_URL=           embedding 地址；留空从 LOCAL_LLM_URL 推导
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

INDEX_FILE = Path(os.getenv("LOCAL_RAG_INDEX", "data/local_rag/index.json"))
TOP = max(1, int(float(os.getenv("LOCAL_RAG_TOP", "4") or 4)))
VECTOR_ON = str(os.getenv("LOCAL_RAG_VECTOR", "0")).strip().lower() in (
    "1", "true", "yes", "on")
EMBED_MODEL = (os.getenv("LOCAL_EMBED_MODEL", "bge-m3") or "bge-m3").strip()
EMBED_TIMEOUT = max(1.0, float(os.getenv("LOCAL_EMBED_TIMEOUT", "2.5") or 2.5))

_INDEX_CACHE = {"mtime": 0.0, "data": None}


def empty_recall() -> dict:
    return {"facts": [], "events": [], "emotions": [],
            "self_state": "", "source": "local"}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


_STOP = set("的了是我你他她它们在和与就都也很还又吗呢吧啊呀哦嗯这那哪个什怎么为什么可以一个我们你们他们她们它们")


def _bigrams(text: str) -> set:
    """中文二元 + 英文/数字词；用来做一次「字面相关性」闸门。"""
    s = str(text or "").lower()
    out = set(re.findall(r"[a-z0-9_]{2,}", s))
    cjk = re.sub(r"[^\u4e00-\u9fff]", "", s)
    for i in range(len(cjk) - 1):
        bg = cjk[i:i + 2]
        if bg not in _STOP:
            out.add(bg)
    return out


def _overlap(query: str, text: str) -> bool:
    qb = _bigrams(query)
    if not qb:
        return True
    hit = len(qb & _bigrams(text))
    # 长问题至少命中 2 个二元词才算相关，避免一个「问题」把无关旧事全捞出来
    return hit >= 2 if len(qb) >= 5 else hit >= 1


def _dedupe(items: list, limit: int) -> list:
    out, seen = [], set()
    for s in items:
        t = str(s or "").strip().strip("*-· ")
        if not t:
            continue
        k = _norm(t)[:40]
        if k in seen:
            continue
        seen.add(k)
        out.append(t[:160])
        if len(out) >= limit:
            break
    return out


# ================= 向量索引（可选） =================
def _load_index() -> dict | None:
    try:
        if not INDEX_FILE.exists():
            return None
        mt = INDEX_FILE.stat().st_mtime
        if _INDEX_CACHE["data"] is not None and _INDEX_CACHE["mtime"] == mt:
            return _INDEX_CACHE["data"]
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8") or "{}")
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return None
        _INDEX_CACHE["data"] = data
        _INDEX_CACHE["mtime"] = mt
        return data
    except Exception as e:
        logger.debug(f"[LOCALRAG] 读索引失败: {type(e).__name__}: {e}")
        return None


def _embed_url() -> str:
    u = (os.getenv("LOCAL_EMBED_URL", "") or "").strip()
    if u:
        return u
    base = (os.getenv("LOCAL_LLM_URL", "") or "").strip()
    if not base:
        base = "http://127.0.0.1:11434"
    base = base.rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return base + "/api/embeddings"


async def _embed(text: str) -> list | None:
    try:
        import httpx
    except Exception:
        return None
    payload = {"model": EMBED_MODEL, "prompt": str(text or "")[:1200]}
    try:
        async with httpx.AsyncClient(timeout=EMBED_TIMEOUT, trust_env=False) as c:
            r = await c.post(_embed_url(), json=payload)
            if r.status_code != 200:
                return None
            data = r.json() or {}
            vec = data.get("embedding")
            return vec if isinstance(vec, list) and vec else None
    except Exception as e:
        logger.debug(f"[LOCALRAG] embedding 失败: {type(e).__name__}: {e}")
        return None


def _cos(a: list, b: list) -> float:
    try:
        if len(a) != len(b) or not a:
            return 0.0
        dot = sum(float(x) * float(y) for x, y in zip(a, b))
        na = math.sqrt(sum(float(x) * float(x) for x in a))
        nb = math.sqrt(sum(float(y) * float(y) for y in b))
        return dot / (na * nb) if na and nb else 0.0
    except Exception:
        return 0.0


async def _vector_facts(query: str, limit: int) -> list:
    if not VECTOR_ON:
        return []
    idx = _load_index()
    if not idx:
        return []
    if str(idx.get("model") or "") != EMBED_MODEL:
        logger.debug("[LOCALRAG] 索引模型与 LOCAL_EMBED_MODEL 不一致，跳过向量路")
        return []
    qv = await _embed(query)
    if not qv:
        return []
    scored = []
    for it in idx.get("items") or []:
        v = it.get("vec")
        if not isinstance(v, list):
            continue
        s = _cos(qv, v)
        if s >= 0.28:
            scored.append((s, str(it.get("text") or "")))
    scored.sort(key=lambda x: -x[0])
    return [t for _, t in scored[:limit]]


# ================= 主入口 =================
async def recall(
    query: str,
    *,
    speaker_qq: str = "",
    mood_value: float = 0.0,
    recent_ctx: list | None = None,
    gid: str = "",
    limit: int | None = None,
) -> dict:
    """本地版「图书馆」：记忆 + 档案 + 设定 + 可选向量。永不抛异常。"""
    q = str(query or "").strip()
    if not q:
        return empty_recall()
    n = max(1, int(limit or TOP))
    facts: list = []
    events: list = []

    # ① 长期记忆（近期主力）
    try:
        from . import memory_v2
        hits = memory_v2.recall(
            q, limit=n + 2, speaker_qq=str(speaker_qq or ""),
            gid=str(gid or ""), mark_hit=False)
        for h in hits or []:
            line = str(h.get("title") or h.get("summary") or "").strip()
            text = str(h.get("text") or "").strip()
            if text and len(text) > len(line):
                # 原文更有信息量，但别太长
                line = f"{line}：{text[:110]}" if line and line not in text else text[:150]
            # memory_v2 的 score 混了重要性/时间/情绪，不是纯相关性；
            # 再加一道字面闸门，避免「量子力学」这种无关问题把旧事全捞出来。
            if line and _overlap(q, line):
                facts.append(line)
    except Exception as e:
        logger.debug(f"[LOCALRAG] memory 检索失败: {type(e).__name__}: {e}")

    # ② 档案库（30 天以前）
    try:
        from . import archive
        if archive.enabled():
            hits = archive.recall(q, limit=n, gid=str(gid or ""))
            for h in hits or []:
                who = str(h.get("who") or "").strip()
                ago = str(h.get("ago") or "").strip()
                txt = str(h.get("summary") or h.get("text") or "").strip()
                if not txt:
                    continue
                prefix = "｜".join(x for x in (ago, who) if x)
                facts.append(f"{prefix}：{txt}" if prefix else txt)
                events.append(f"{ago or ''}{who or ''}：{txt[:80]}")
    except Exception as e:
        logger.debug(f"[LOCALRAG] archive 检索失败: {type(e).__name__}: {e}")

    # ③ 设定/梗（关键词触发）
    try:
        if gid:
            from . import lorebook
            hit = lorebook.scan(str(gid), q) or {}
            for line in (hit.get("before") or [])[:2]:
                facts.append(str(line).lstrip("· ").strip())
    except Exception as e:
        logger.debug(f"[LOCALRAG] lorebook 检索失败: {type(e).__name__}: {e}")

    # ④ 可选向量路
    try:
        facts.extend(await _vector_facts(q, n))
    except Exception as e:
        logger.debug(f"[LOCALRAG] 向量检索失败: {type(e).__name__}: {e}")

    facts = _dedupe(facts, n)

    # 自己现在的心情（给 recall 的 self_state 字段，和 node 版一致）
    self_state = ""
    try:
        from . import mood
        m = mood.get_mood("")
        self_state = str(m.get("label") or "").strip()
    except Exception:
        pass

    return {
        "facts": facts,
        "events": _dedupe(events, n),
        "emotions": [],
        "self_state": self_state,
        "source": "local",
    }


def stats_text() -> str:
    idx = _load_index()
    n = len((idx or {}).get("items") or [])
    return (f"· 本地检索：TOP={TOP}｜向量={'开' if VECTOR_ON else '关'}"
            f"｜索引 {n} 条" + (f"（{INDEX_FILE}）" if n else "（未建）"))
