# services/style_vec.py
"""语气候选的向量检索（2026-12-03）。

为什么需要：
  BM25 检索梗很难——梗不一定带梗词（「急了」不一定出现「梗」）。
  用户原话：「肯定要加上向量检索，拿梗句去检索……语义检索才能拿到更多结果。」

数据：
  · 索引：`data/style_packs/index.json`（`scripts/style_packs_index.py` 生成）
  · embedding：DashScope OpenAI 兼容 `/embeddings`（默认 text-embedding-v4）
  · 运行时查询失败/超时 → 返回空，`style_packs` 自动退回 BM25/规则，不影响聊天。
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

try:
    import httpx
except Exception:  # pragma: no cover
    httpx = None

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

from core import tuning

ENABLED = bool(tuning.i("STYLE_PACKS_VECTOR"))
INDEX_FILE = Path(os.getenv("STYLE_VEC_INDEX", "data/style_packs/index.json"))
MODEL = (os.getenv("STYLE_EMBED_MODEL", "text-embedding-v4") or "").strip()
TIMEOUT = max(0.2, tuning.f("STYLE_PACKS_VEC_TIMEOUT"))
MAX_ITEMS = 800

_CACHE: dict = {}
_IDX = {"mtime": 0.0, "data": None}


def _url() -> str:
    u = (os.getenv("STYLE_EMBED_URL", "") or "").strip()
    if u:
        return u
    base = (os.getenv("DASHSCOPE_BASE_URL", "") or "").strip().rstrip("/")
    if not base:
        base = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    return base + "/embeddings"


def _key() -> str:
    return (os.getenv("STYLE_EMBED_KEY", "")
            or os.getenv("DASHSCOPE_API_KEY", "") or "").strip()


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


def embed(text: str) -> list | None:
    """同步 embedding（带 128 条缓存）。失败返回 None。"""
    if not ENABLED or httpx is None:
        return None
    s = " ".join(str(text or "").split())[:300]
    if not s:
        return None
    now = time.time()
    hit = _CACHE.get(s)
    if hit and now - float(hit[0]) < 3600:
        return hit[1]
    key = _key()
    if not key:
        return None
    try:
        with httpx.Client(timeout=TIMEOUT, trust_env=False) as c:
            r = c.post(_url(), headers={"Authorization": f"Bearer {key}"},
                       json={"model": MODEL, "input": s})
            if r.status_code != 200:
                logger.debug(f"[STYLE-VEC] embed {r.status_code}: {r.text[:120]}")
                return None
            data = r.json() or {}
            vec = ((data.get("data") or [{}])[0] or {}).get("embedding")
            if not isinstance(vec, list) or not vec:
                return None
            _CACHE[s] = (now, vec)
            if len(_CACHE) > 128:
                for k in list(_CACHE)[:32]:
                    _CACHE.pop(k, None)
            return vec
    except Exception as e:
        logger.debug(f"[STYLE-VEC] embed 失败: {type(e).__name__}: {e}")
        return None


def embed_many(texts: list, batch: int = 10) -> list:
    """批量 embedding（建索引脚本用）；失败的位置返回 None。"""
    if not ENABLED or httpx is None:
        return [None] * len(texts)
    key = _key()
    if not key:
        return [None] * len(texts)
    out = []
    batch = max(1, min(10, int(batch or 10)))
    for start in range(0, len(texts), batch):
        chunk = [" ".join(str(x or "").split())[:300] for x in texts[start:start + batch]]
        try:
            with httpx.Client(timeout=max(5.0, TIMEOUT * 5), trust_env=False) as c:
                r = c.post(_url(), headers={"Authorization": f"Bearer {key}"},
                           json={"model": MODEL, "input": chunk})
                if r.status_code != 200:
                    logger.warning(f"[STYLE-VEC] batch {start} {r.status_code}: {r.text[:120]}")
                    out.extend([None] * len(chunk))
                    continue
                data = (r.json() or {}).get("data") or []
                by_i = {int(x.get("index", i)): x.get("embedding")
                        for i, x in enumerate(data)}
                for i in range(len(chunk)):
                    out.append(by_i.get(i))
        except Exception as e:
            logger.warning(f"[STYLE-VEC] batch {start} 失败: {type(e).__name__}: {e}")
            out.extend([None] * len(chunk))
    return out


def load_index() -> dict:
    try:
        m = INDEX_FILE.stat().st_mtime
    except Exception:
        return {}
    if _IDX["data"] is not None and _IDX["mtime"] == m:
        return _IDX["data"] or {}
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8") or "{}")
        _IDX["mtime"] = m
        _IDX["data"] = data if isinstance(data, dict) else {}
        return _IDX["data"] or {}
    except Exception:
        return {}


def scores(query: str) -> dict:
    """返回 {文本: cosine}；索引不存在/查询失败 → 空。"""
    if not ENABLED:
        return {}
    idx = load_index()
    items = idx.get("items") or []
    if not items:
        return {}
    if str(idx.get("model") or "") != MODEL:
        logger.debug("[STYLE-VEC] 索引模型与当前模型不一致，跳过")
        return {}
    qv = embed(query)
    if not qv:
        return {}
    out = {}
    for it in items[:MAX_ITEMS]:
        v = it.get("v")
        if not isinstance(v, list):
            continue
        s = _cos(qv, v)
        if s > 0:
            out[str(it.get("t") or "")] = s
    return out
