# services/embed.py
"""统一向量入口：本地 Ollama → API（DashScope）→ 放弃。

2026-12-08 用户：「可能是 node 没开。我们可以写一套降级逻辑。」

真机现状：
  · `LOCAL_LLM_URL=http://127.0.0.1:11434/v1` → **connection refused**（节点没起）
  · `DASHSCOPE_API_KEY` 可用，`text-embedding-v3` 实测 512 维、能用
所以降级链默认是：local → dashscope。本地一起就自动优先本地（免费、快）。

设计约束：
  · **绝不抛异常**：拿不到就返回 None，调用方自己退到词表/规则。
  · 进程内 LRU + 磁盘缓存：同一句话只算一次（表情标签表每轮都要用）。
  · 熔断：某家连不上就 60 秒内不再试，避免每轮都白等一个 timeout。

配置：
    EMBED_PROVIDER=local|dashscope|<自定义>     （默认 local）
    EMBED_FALLBACK=dashscope                   （默认见下）
    EMBED_MODEL=text-embedding-v3
    EMBED_DIM=512
    EMBED_CACHE=data/embed_cache.json
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from nonebot import logger

CACHE_FILE = Path(os.getenv("EMBED_CACHE", "data/embed_cache.json"))
CACHE_MAX = int(os.getenv("EMBED_CACHE_MAX", "4000") or 4000)
TIMEOUT = float(os.getenv("EMBED_TIMEOUT", "8") or 8)
COOLDOWN = float(os.getenv("EMBED_COOLDOWN", "60") or 60)
DIM = int(os.getenv("EMBED_DIM", "512") or 512)
# 单批上限：DashScope text-embedding-v3 一批最多 10 条，超了直接 400。
BATCH = max(1, int(os.getenv("EMBED_BATCH", "10") or 10))

_MEM: dict[str, list] = {}
_DEAD: dict[str, float] = {}
_LOADED = False
STATS = {"hit": 0, "miss": 0, "fail": 0, "by": {}}


def _key(text: str) -> str:
    return hashlib.sha1(str(text or "").encode("utf-8")).hexdigest()[:20]


def _load() -> None:
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    try:
        if CACHE_FILE.is_file():
            d = json.loads(CACHE_FILE.read_text(encoding="utf-8") or "{}")
            if isinstance(d, dict):
                for k, v in list(d.items())[-CACHE_MAX:]:
                    if isinstance(v, list) and v:
                        _MEM[k] = v
    except Exception as e:
        logger.debug(f"[EMBED] 读缓存失败: {type(e).__name__}: {e}")


def _save() -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        items = list(_MEM.items())[-CACHE_MAX:]
        CACHE_FILE.write_text(json.dumps(dict(items), ensure_ascii=False),
                              encoding="utf-8")
    except Exception as e:
        logger.debug(f"[EMBED] 写缓存失败: {type(e).__name__}: {e}")


def cosine(a, b) -> float:
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    dot = sum(float(a[i]) * float(b[i]) for i in range(n))
    na = sum(float(x) * float(x) for x in a[:n]) ** 0.5
    nb = sum(float(x) * float(x) for x in b[:n]) ** 0.5
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


async def _call(p: dict, texts: list[str]) -> list | None:
    """向一个 provider 要向量；失败返回 None（不抛）。"""
    name = str(p.get("provider") or "")
    if _DEAD.get(name, 0) > time.time():
        return None
    base = str(p.get("base_url") or "").rstrip("/")
    if not base:
        return None
    url = base + ("/embeddings" if not base.endswith("/embeddings") else "")
    payload = {"model": p.get("model") or "", "input": list(texts)}
    headers = {"Content-Type": "application/json"}
    if p.get("api_key"):
        headers["Authorization"] = f"Bearer {p['api_key']}"
    try:
        import httpx
        async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=3.0),
                                     trust_env=False) as c:
            r = await c.post(url, json=payload, headers=headers)
            if r.status_code >= 400:
                # 有些端点不认 dimensions，去掉再试一次
                r = await c.post(url, json={"model": payload["model"],
                                            "input": list(texts)}, headers=headers)
            r.raise_for_status()
            data = r.json()
        rows = data.get("data") or []
        vecs = [row.get("embedding") or [] for row in rows]
        if len(vecs) != len(texts) or not all(vecs):
            raise ValueError("返回条数/内容不匹配")
        STATS["by"][name] = int(STATS["by"].get(name) or 0) + 1
        return vecs
    except Exception as e:
        _DEAD[name] = time.time() + COOLDOWN
        logger.info(f"[EMBED] {name} 不可用（{COOLDOWN:.0f}s 内跳过）："
                    f"{type(e).__name__}: {str(e)[:80]}")
        return None


async def embed_many(texts: list[str], *, force: bool = False) -> list | None:
    """批量取向量；返回与输入等长的列表，任一失败返回 None。"""
    _load()
    items = [str(t or "") for t in texts]
    if not items:
        return []
    out: list = [None] * len(items)
    todo = []
    for i, t in enumerate(items):
        k = _key(t)
        if not force and k in _MEM:
            out[i] = _MEM[k]
            STATS["hit"] += 1
        else:
            todo.append((i, t, k))
    if todo:
        from . import providers
        for p in providers.chain("embed"):
            # 2026-12-08 真机：DashScope 的 /embeddings 单批有上限（40 个标签
            # 一次发过去直接 400）。分块发，块大小可配。
            got: list = []
            ok_p = True
            for i in range(0, len(todo), BATCH):
                chunk = todo[i:i + BATCH]
                vecs = await _call(p, [t for _, t, _ in chunk])
                if not vecs:
                    ok_p = False
                    break
                got.extend(vecs)
            if not ok_p or len(got) != len(todo):
                continue
            for (i, _t, k), v in zip(todo, got):
                out[i] = v
                _MEM[k] = v
            STATS["miss"] += len(got)
            _save()
            break
        else:
            STATS["fail"] += 1
            return None
    return out if all(v for v in out) else None


async def embed_one(text: str) -> list | None:
    r = await embed_many([text])
    return r[0] if r else None


def status() -> str:
    try:
        from . import providers
        ch = providers.chain("embed")
        chain = " → ".join(f"{p['provider']}:{p['model']}" for p in ch) or "（空）"
    except Exception:
        chain = "（读不到）"
    dead = [k for k, v in _DEAD.items() if v > time.time()]
    return (f"▍向量\n· 链：{chain}\n· 缓存 {len(_MEM)} 条"
            f"（hit {STATS['hit']} / miss {STATS['miss']} / fail {STATS['fail']}）"
            f"\n· 熔断中：{', '.join(dead) or '无'}")
