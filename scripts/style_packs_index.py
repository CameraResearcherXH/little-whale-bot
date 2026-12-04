#!/usr/bin/env python3
"""给 style_packs 建向量索引（2026-12-03）。

梗不一定带梗词，BM25 很难召回；这个脚本把每条语料用 embedding 编码，
运行时 `style_packs` 用余弦相似度补充排序。

用法：
  python scripts/style_packs_index.py
  python scripts/style_packs_index.py --batch 10
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services import style_packs, style_vec  # noqa: E402

OUT = Path("data/style_packs/index.json")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=10)
    args = ap.parse_args()

    rows = style_packs._load()
    # 去重（同一条文本只编码一次）
    texts, seen = [], set()
    for r in rows:
        t = str(r.get("t") or "").strip()
        if t and t not in seen:
            seen.add(t)
            texts.append(t)
    print(f"语料 {len(rows)} 条，去重后 {len(texts)} 条｜model={style_vec.MODEL}")
    if not texts:
        return 1
    vecs = style_vec.embed_many(texts, batch=args.batch)
    items = [{"t": t, "v": v} for t, v in zip(texts, vecs) if isinstance(v, list) and v]
    print(f"成功 {len(items)}/{len(texts)} 条")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "model": style_vec.MODEL,
        "dim": len(items[0]["v"]) if items else 0,
        "items": items,
    }, ensure_ascii=False), encoding="utf-8")
    print(f"写入 {OUT}（{OUT.stat().st_size // 1024}KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
