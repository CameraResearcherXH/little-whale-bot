#!/usr/bin/env python3
# scripts/local_rag_index.py
"""给本地 RAG 建向量索引（可选，但推荐）。

原理：
  把 memory_v2 的长期记忆 + archive.db 的旧档案取出来，
  用 Ollama 的 embedding 模型（默认 bge-m3）算向量，存成
  `data/local_rag/index.json`；`LOCAL_RAG_VECTOR=1` 时 local_rag 会用它。

用法（先确保 Ollama 在跑）：
    ollama pull bge-m3
    python3 scripts/local_rag_index.py                 # 全量重建
    python3 scripts/local_rag_index.py --limit 3000
    python3 scripts/local_rag_index.py --model nomic-embed-text

环境变量：
    LOCAL_EMBED_MODEL=bge-m3
    LOCAL_EMBED_URL=            # 留空从 LOCAL_LLM_URL 推导
    LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions

没有 Ollama 也能用：不建索引，`LOCAL_RAG_VECTOR=0` 时纯 BM25 已经可用。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_OUT = Path(os.getenv("LOCAL_RAG_INDEX", "data/local_rag/index.json"))


def _embed_url() -> str:
    u = (os.getenv("LOCAL_EMBED_URL", "") or "").strip()
    if u:
        return u
    base = (os.getenv("LOCAL_LLM_URL", "") or "").strip() or "http://127.0.0.1:11434"
    base = base.rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    return base + "/api/embeddings"


def collect_memories(limit: int) -> list[dict]:
    out = []
    try:
        from services import memory_v2
        items = memory_v2.list_items(limit=limit)
        for d in list(items)[:max(1, int(limit))]:
            mid = str(d.get("id") or "")
            if not mid:
                continue
            text = ""
            try:
                text = str(memory_v2.recall_detail(mid) or "")
            except Exception:
                text = ""
            if not text:
                text = str(d.get("summary") or d.get("title") or "")
            text = text.strip()
            if text:
                out.append({"id": f"mem:{mid}", "source": "memory", "text": text[:800]})
    except Exception as e:
        print(f"⚠️ 读记忆失败：{type(e).__name__}: {e}")
    return out


def collect_archive(limit: int) -> list[dict]:
    out = []
    db = Path(os.getenv("ARCHIVE_DB", "data/archive.db"))
    if not db.exists():
        print(f"ℹ️ 没有档案库 {db}，跳过")
        return out
    try:
        c = sqlite3.connect(str(db))
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT id, text FROM archive ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        c.close()
        for r in rows:
            text = str(r["text"] or "").strip()
            if text:
                out.append({"id": f"arc:{r['id']}", "source": "archive",
                            "text": text[:800]})
    except Exception as e:
        print(f"⚠️ 读档案失败：{type(e).__name__}: {e}")
    return out


async def _embed_all(items: list[dict], model: str, batch: int) -> list[dict]:
    try:
        import httpx
    except Exception:
        print("❌ 缺 httpx：pip install httpx")
        return []
    url = _embed_url()
    print(f"🔗 embedding 端点：{url}｜模型：{model}")
    sem = asyncio.Semaphore(batch)
    done = {"n": 0}
    out: list[dict] = []
    lock = asyncio.Lock()

    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        async def one(it: dict):
            async with sem:
                try:
                    r = await client.post(url, json={
                        "model": model, "prompt": it["text"][:1200]})
                    if r.status_code != 200:
                        return
                    vec = (r.json() or {}).get("embedding")
                    if not isinstance(vec, list) or not vec:
                        return
                    it = dict(it)
                    it["vec"] = [round(float(x), 5) for x in vec]
                    async with lock:
                        out.append(it)
                        done["n"] += 1
                        if done["n"] % 50 == 0:
                            print(f"  … {done['n']}/{len(items)}")
                except Exception:
                    return

        await asyncio.gather(*(one(it) for it in items))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=3000, help="每类最多取多少条")
    ap.add_argument("--model", default=os.getenv("LOCAL_EMBED_MODEL", "bge-m3"))
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--dry-run", action="store_true", help="只统计条数，不算向量")
    args = ap.parse_args()

    items = collect_memories(args.limit) + collect_archive(args.limit)
    print(f"📚 待索引：记忆 + 档案共 {len(items)} 条")
    if not items:
        print("没有可索引的内容（先积累记忆/档案，或检查 MEMORY_BACKEND）")
        return 0
    if args.dry_run:
        return 0

    vecs = asyncio.run(_embed_all(items, args.model, max(1, args.batch)))
    if not vecs:
        print("❌ 一条向量都没算出来：检查 Ollama 是否在跑、模型是否已 pull")
        return 1
    dim = len(vecs[0]["vec"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model": args.model,
        "dim": dim,
        "built_at": time.time(),
        "count": len(vecs),
        "items": vecs,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"✅ 索引已写入 {out}（{len(vecs)} 条 / {dim} 维）")
    print("   在 .env 设 LOCAL_RAG_VECTOR=1 后重启生效")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
