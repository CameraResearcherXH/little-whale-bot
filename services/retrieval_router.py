# services/retrieval_router.py
"""统一检索入口（RetrievalRouter）。

现在收四层：
  · memory  近期记忆（memory_v2，近 30 天，毫秒级）
  · archive 个人档案库（archive，30 天以前，本地 sqlite）
  · library 外部图书馆 / RAG（agent_client，可能 5~14s，按需）
  · web     现查网页（web_search，按需）

不在这里做「场景 → 分数」硬规则。要不要查、查哪层由模型通过
recall / 未来的 memory_search 工具决定；这里只负责：
  · 并行/顺序执行被选中的层
  · 合并、去重、截断
  · 返回统一 bundle（source/status/hits/confidence/cost_ms）
  · 渲染成模型能直接读的短文本

library / web 先留接口，不在这里偷偷联网。
"""
from __future__ import annotations

import asyncio
import time

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)


DEFAULT_LAYERS = ("memory", "archive")
MAX_HITS = 8


def _norm_hit(source: str, h: dict) -> dict:
    return {
        "source": source,
        "id": str(h.get("id") or ""),
        "summary": str(h.get("summary") or h.get("text") or "")[:160],
        "ago": str(h.get("ago") or ""),
        "who": str(h.get("who") or ""),
        "score": float(h.get("score") or h.get("cover") or 0.0),
    }


async def _memory(query: str, *, limit: int, gid: str, speaker_qq: str) -> dict:
    t0 = time.monotonic()
    try:
        from . import memory_v2
        hits = await asyncio.to_thread(
            memory_v2.recall, query, limit=limit,
            speaker_qq=speaker_qq, gid=gid)
        return {
            "source": "memory", "status": "ok",
            "hits": [_norm_hit("memory", h) for h in (hits or [])],
            "cost_ms": round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as e:
        logger.debug(f"[RETRIEVAL] memory 失败: {type(e).__name__}: {e}")
        return {"source": "memory", "status": "error",
                "error": f"{type(e).__name__}: {e}", "hits": [],
                "cost_ms": round((time.monotonic() - t0) * 1000, 1)}


async def _archive(query: str, *, limit: int, gid: str) -> dict:
    t0 = time.monotonic()
    try:
        from . import archive
        if not archive.enabled():
            return {"source": "archive", "status": "off", "hits": [],
                    "cost_ms": 0.0}
        hits = await asyncio.to_thread(
            archive.recall, query, limit=limit, gid=gid)
        return {
            "source": "archive", "status": "ok",
            "hits": [_norm_hit("archive", h) for h in (hits or [])],
            "cost_ms": round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as e:
        logger.debug(f"[RETRIEVAL] archive 失败: {type(e).__name__}: {e}")
        return {"source": "archive", "status": "error",
                "error": f"{type(e).__name__}: {e}", "hits": [],
                "cost_ms": round((time.monotonic() - t0) * 1000, 1)}


async def _library(query: str, *, limit: int, gid: str,
                   speaker_qq: str) -> dict:
    t0 = time.monotonic()
    try:
        import inspect
        from . import agent_client
        kwargs = {"speaker_qq": speaker_qq, "timeout": 8.0}
        try:
            if "gid" in inspect.signature(agent_client.recall).parameters:
                kwargs["gid"] = gid
        except Exception:
            pass
        out = await agent_client.recall(query, **kwargs)
        facts = list((out or {}).get("facts") or [])
        hits = [_norm_hit("library", {
            "summary": str(x), "score": 0.0,
        }) for x in facts[:max(1, int(limit or 5))]]
        return {
            "source": "library", "status": "ok", "hits": hits,
            "cost_ms": round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as e:
        logger.debug(f"[RETRIEVAL] library 失败: {type(e).__name__}: {e}")
        return {"source": "library", "status": "error",
                "error": f"{type(e).__name__}: {e}", "hits": [],
                "cost_ms": round((time.monotonic() - t0) * 1000, 1)}


async def _web(query: str, *, limit: int) -> dict:
    t0 = time.monotonic()
    try:
        from .web_search import fetch_web_search
        text = str(await fetch_web_search(query) or "").strip()
        hits = []
        if text:
            hits.append(_norm_hit("web", {
                "summary": text[:1200], "score": 0.0,
            }))
        return {
            "source": "web", "status": "ok" if hits else "empty",
            "hits": hits,
            "cost_ms": round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as e:
        logger.debug(f"[RETRIEVAL] web 失败: {type(e).__name__}: {e}")
        return {"source": "web", "status": "error",
                "error": f"{type(e).__name__}: {e}", "hits": [],
                "cost_ms": round((time.monotonic() - t0) * 1000, 1)}


async def search(
    query: str,
    *,
    layers=DEFAULT_LAYERS,
    limit: int = 5,
    gid: str = "",
    speaker_qq: str = "",
) -> dict:
    """查指定层；返回统一 bundle。"""
    q = str(query or "").strip()
    if not q:
        return {"query": "", "layers": [], "hits": [], "confidence": 0.0,
                "cost_ms": 0.0}
    want = tuple(dict.fromkeys(
        str(x).strip().lower() for x in (layers or DEFAULT_LAYERS)
        if str(x).strip()))
    if "both" in want or "auto" in want:
        want = DEFAULT_LAYERS
    if "all" in want:
        want = ("memory", "archive", "library", "web")
    per = max(1, int(limit or 5))
    tasks = []
    if "memory" in want:
        tasks.append(_memory(q, limit=per, gid=gid, speaker_qq=speaker_qq))
    if "archive" in want:
        tasks.append(_archive(q, limit=per, gid=gid))
    if "library" in want:
        tasks.append(_library(q, limit=per, gid=gid, speaker_qq=speaker_qq))
    if "web" in want:
        tasks.append(_web(q, limit=per))
    if not tasks:
        return {"query": q, "layers": [], "hits": [], "confidence": 0.0,
                "cost_ms": 0.0}

    t0 = time.monotonic()
    rows = await asyncio.gather(*tasks)
    hits = []
    for r in rows:
        hits.extend(r.get("hits") or [])
    # 去重：同一条摘要只留一次；memory 在前（更新更近）
    seen = set()
    uniq = []
    for h in hits:
        key = (h.get("summary") or "")[:60]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(h)
    uniq = uniq[:max(1, int(limit or MAX_HITS))]
    ok_layers = [r for r in rows if r.get("status") == "ok"]
    confidence = 0.0
    if uniq:
        confidence = min(1.0, 0.45 + 0.1 * len(uniq))
    return {
        "query": q,
        "layers": [{"source": r.get("source"), "status": r.get("status"),
                    "n": len(r.get("hits") or []),
                    "cost_ms": r.get("cost_ms", 0.0),
                    **({"error": r["error"]} if r.get("error") else {})}
                   for r in rows],
        "hits": uniq,
        "confidence": round(confidence, 2),
        "cost_ms": round((time.monotonic() - t0) * 1000, 1),
        "ok_layers": len(ok_layers),
    }


def render(bundle: dict) -> str:
    """bundle -> 模型可读短文本；只给摘要和来源，不给全文。"""
    hits = (bundle or {}).get("hits") or []
    if not hits:
        return ""
    lines = []
    _labels = {"memory": "近期", "archive": "旧档",
               "library": "图书馆", "web": "网页"}
    for i, h in enumerate(hits, 1):
        src = _labels.get(str(h.get("source") or ""), "检索")
        ago = f"{h.get('ago')}｜" if h.get("ago") else ""
        who = f"{h.get('who')}：" if h.get("who") else ""
        lines.append(f"{i}. [{src}] {ago}{who}{h.get('summary') or ''}")
    return "\n".join(lines)


def describe(bundle: dict) -> str:
    """给日志/诊断的一行摘要。"""
    layers = (bundle or {}).get("layers") or []
    parts = [f"{x.get('source')}={x.get('status')}:{x.get('n')}" for x in layers]
    return (f"q={str((bundle or {}).get('query') or '')[:40]!r} "
            f"hits={len((bundle or {}).get('hits') or [])} "
            f"conf={(bundle or {}).get('confidence', 0)} "
            f"{' '.join(parts)}")
