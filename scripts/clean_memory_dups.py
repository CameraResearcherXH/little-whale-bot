#!/usr/bin/env python3
# scripts/clean_memory_dups.py
"""清理记忆里的两类垃圾（2026-12-01）。

1) **同 turn_id 多份**：`turn` 占位 + `auto` 对话对各写一条。
   保留 detail 最长的那份（通常是 auto，含「你之前的回复」）。
2) **分段模板污染**：detail 以「（这一段群聊共」开头的，是 prompt 模板被当成
   消息写进记忆（真机抓到），不是任何人的原话 → 删除。

用法（容器内，工作目录 /app）：
    python scripts/clean_memory_dups.py --dry-run   # 只看会删哪些
    python scripts/clean_memory_dups.py             # 真删
"""
import os
import sqlite3
import sys

DB = os.getenv("MEMORY_DB", "data/memory.db")
TEMPLATE_PREFIX = "（这一段群聊共"


def main() -> int:
    dry = "--dry-run" in sys.argv
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row

    # ---- 1) 同 turn_id 多份 ----
    dup_groups = c.execute(
        "SELECT turn_id, count(*) n FROM memories "
        "WHERE turn_id IS NOT NULL AND turn_id != '' "
        "GROUP BY turn_id HAVING n > 1").fetchall()
    drop_ids = []
    for g in dup_groups:
        rows = c.execute(
            "SELECT id, length(detail) L, source FROM memories "
            "WHERE turn_id=? ORDER BY L DESC, ts ASC", (g["turn_id"],)).fetchall()
        if len(rows) <= 1:
            continue
        keep = rows[0]["id"]
        for r in rows[1:]:
            drop_ids.append((r["id"], f"dup:{g['turn_id']}", r["L"]))

    # ---- 2) 分段模板污染 ----
    # ⚠️ 真机抓到的不只是「以模板开头」，还有 `苏晓霜：（这一段群聊共 4 条…`
    #    所以用**包含**匹配（正常聊天不会说这句话）。
    tpl = c.execute(
        "SELECT id, length(detail) L FROM memories WHERE detail LIKE ?",
        ("%" + TEMPLATE_PREFIX + "%",)).fetchall()
    for r in tpl:
        drop_ids.append((r["id"], "template", r["L"]))

    # ---- 3) 同一轮两份（老数据：turn 有 turn_id、auto 是 NULL）----
    # 严格条件：about_qq 相同 + ts 差 <10s + 一条有 turn_id 一条 NULL
    #          + 长的那条包含短的前 20 字。不会误杀「表哥/表姐」（它们隔几十分钟）。
    turns = c.execute(
        "SELECT id, turn_id, about_qq, ts, detail FROM memories "
        "WHERE turn_id IS NOT NULL AND turn_id != ''").fetchall()
    merged = 0
    for t in turns:
        head = (t["detail"] or "")[:20]
        if not head:
            continue
        rows = c.execute(
            "SELECT id, detail, length(detail) L FROM memories "
            "WHERE turn_id IS NULL AND about_qq=? AND abs(ts-?)<10 "
            "AND detail LIKE ? ORDER BY L DESC LIMIT 1",
            (t["about_qq"], t["ts"], "%" + head + "%")).fetchall()
        if not rows:
            continue
        auto = rows[0]
        if auto["L"] > len(t["detail"] or ""):
            # auto 更全 → 删 turn，把 turn_id 转给 auto（以后幂等）
            drop_ids.append((t["id"], f"merged->auto:{t['turn_id']}",
                             len(t["detail"] or "")))
            merged += 1
            if not dry:
                # ⚠️ turn_id 是 UNIQUE：必须先把 turn 的让出来，再转给 auto
                c.execute("UPDATE memories SET turn_id=NULL WHERE id=?", (t["id"],))
                c.execute("UPDATE memories SET turn_id=? WHERE id=?",
                          (t["turn_id"], auto["id"]))
    print(f"同轮两份合并 {merged} 组（保留 auto 那份）")

    print(f"同 turn_id 重复组 {len(dup_groups)} 个")
    print(f"分段模板污染 {len(tpl)} 条")
    print(f"合计待删 {len(drop_ids)} 条")
    for i, (mid, why, ln) in enumerate(drop_ids[:10], 1):
        print(f"  {i}. {mid} ({why}, detail {ln} 字)")

    if dry or not drop_ids:
        print("[dry-run] 未改动" if dry else "没有要删的")
        return 0

    ids = [x[0] for x in drop_ids]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = "DELETE FROM memories WHERE id IN (%s)" % ",".join("?" * len(chunk))
        c.execute(q, chunk)
        c.execute("DELETE FROM memory_tags WHERE memory_id IN (%s)"
                  % ",".join("?" * len(chunk)), chunk)
    c.commit()
    print(f"已删除 {len(ids)} 条（标签同步删除）")

    try:
        c.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
        c.commit()
        print("FTS rebuild 完成")
    except Exception as e:
        print(f"[WARN] FTS rebuild 跳过：{e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
