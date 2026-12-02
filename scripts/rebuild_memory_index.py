#!/usr/bin/env python3
# scripts/rebuild_memory_index.py
"""重算全部记忆的 tokens（title + detail + mind + 高权重标签）并重建 FTS。

背景（2026-12-01 用户）：
  「我们的细化是最详细的，结果有用的一个没有。」
  以前 `memdb.remember` 的 `tokens = tokenize(detail)` —— 只切原话，
  12 万条标签、心理活动（mind）全都没进召回，只在打分时当乘数。

用法（容器内，工作目录 /app）：
    python scripts/rebuild_memory_index.py [--dry-run]
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.memdb import tokenize  # noqa: E402

DB = os.getenv("MEMORY_DB", "data/memory.db")
TAG_MIN_WEIGHT = 0.8
TAG_MAX_CHARS = 400


def build_tokens(detail: str, title: str, mind: str, tag_words: str) -> str:
    return " ".join(tokenize(" ".join(
        x for x in (detail or "", title or "", mind or "", tag_words) if x)))


def main() -> int:
    dry = "--dry-run" in sys.argv
    if not os.path.exists(DB):
        print(f"找不到 {DB}")
        return 1

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row

    # 高权重标签：一次读全，按 memory_id 分组
    tags = {}
    try:
        for r in c.execute(
                "SELECT memory_id, tag_value FROM memory_tags WHERE weight>=?",
                (TAG_MIN_WEIGHT,)):
            tags.setdefault(r["memory_id"], []).append(str(r["tag_value"]))
    except Exception as e:
        print(f"[WARN] 读标签失败（继续，只重算文本）：{e}")

    rows = c.execute("SELECT id, detail, title, mind, tokens FROM memories").fetchall()
    print(f"待重算 {len(rows)} 条，标签覆盖 {len(tags)} 条记忆")

    changed = 0
    for r in rows:
        tw = " ".join(tags.get(r["id"], []))[:TAG_MAX_CHARS]
        toks = build_tokens(r["detail"], r["title"], r["mind"], tw)
        if toks != (r["tokens"] or ""):
            changed += 1
            if not dry:
                c.execute("UPDATE memories SET tokens=? WHERE id=?", (toks, r["id"]))

    if not dry:
        c.commit()
        # external content 表：rebuild 从 memories 重新灌一遍，兜住触发器漏掉的
        try:
            c.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
            c.commit()
            print("FTS rebuild 完成")
        except Exception as e:
            print(f"[WARN] FTS rebuild 跳过：{e}")

    print(f"{'[dry-run] ' if dry else ''}tokens 变更 {changed} 条 / 共 {len(rows)} 条")

    # 自检：用「认亲」查一下（有标签/心理活动的应该能命中）
    try:
        n = c.execute(
            "SELECT count(*) FROM memories_fts WHERE memories_fts MATCH ?",
            ("认亲",)).fetchone()[0]
        print(f"自检：FTS MATCH '认亲' → {n} 条")
    except Exception as e:
        print(f"[WARN] 自检失败：{e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
