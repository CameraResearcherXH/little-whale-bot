#!/usr/bin/env python3
"""定向验证梗百科：用同一段历史 8 句上下文，问 10 个已知/未知梗。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from services import group_scene, llm, memewiki, reply_pipeline

BOT_QQ = "100000010"
TARGETS = [
    "鸡你太美是什么梗",
    "嘉豪是什么梗",
    "红温杨坤是什么梗",
    "去码头整点薯条是什么梗",
    "325是什么梗",
    "不是商单是什么梗",
    "没事哒是什么梗",
    "你行不行啊细狗是什么梗",
    "豪拳是什么梗",
    "椰果坤拳豪到我了是什么梗",
]
OUT = Path("data/eval/memewiki_targeted_report.md")


def load_ctx():
    rows = []
    for f in sorted(Path("data/dialogue").glob("*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if str(r.get("text") or "").strip():
                rows.append(r)
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    by = {}
    for r in rows:
        by.setdefault(str(r.get("gid") or ""), []).append(r)
    # 取一个群最后 8 条
    for gid, seq in by.items():
        if len(seq) >= 8:
            return gid, seq[-8:]
    return "", []


async def one(i, q, gid0, ctx_rows):
    gid = f"evaltg{i}"
    group_scene.replay(gid, [{
        "qq": str(r.get("qq") or ""),
        "who": str(r.get("who") or r.get("name") or ""),
        "text": str(r.get("text") or ""),
        "kind": str(r.get("kind") or "user"),
    } for r in ctx_rows], bot_qq=BOT_QQ)
    ctx = group_scene.history_lines(gid, 8, width=140)
    key = f"group_{gid}"
    b = await reply_pipeline.build(
        session_key=key, gid=gid, text=q,
        speaker_qq="1092502926", speaker_name="测试")
    reply, _ = await llm.call_llm(
        key, q, group_context=ctx, speaker_qq="1092502926",
        speaker_name="测试", no_tools=True, no_library=True,
        staged_text=str(b.get("text") or ""), pipeline_trace=b)
    return {
        "i": i, "q": q, "gid": gid0, "ctx": ctx,
        "stages": b.get("stages") or {}, "blocks": b.get("text") or "",
        "reply": str(reply or ""),
        "hit": [h.get("title") for h in memewiki.scan(q, kind="ask")],
    }


async def main():
    gid0, ctx_rows = load_ctx()
    print(f"上下文群 {gid0}，{len(ctx_rows)} 句", flush=True)
    sem = asyncio.Semaphore(3)

    async def wrap(i, q):
        async with sem:
            return await one(i, q, gid0, ctx_rows)

    results = await asyncio.gather(*[wrap(i, q) for i, q in enumerate(TARGETS, 1)])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    md = ["# 梗百科定向验证", ""]
    for r in results:
        md += [f"## {r['i']}. {r['q']}", "",
               f"**命中**：{r['hit'] or '—'}", "",
               "**8 句上下文**：", "```text", *r["ctx"], "```", "",
               f"**回复**：{r['reply']}", "",
               f"**stages**：`{json.dumps(r['stages'], ensure_ascii=False)}`", "",
               "**所有块**：", "```text", r["blocks"] or "（空）", "```", ""]
    OUT.write_text("\n".join(md), encoding="utf-8")
    for r in results:
        print("\n" + "=" * 60, flush=True)
        print(f"[{r['i']}] {r['q']} | hit={r['hit']}")
        print("stages:", json.dumps(r["stages"], ensure_ascii=False))
        print("reply:", r["reply"][:200].replace("\n", " / "))
        print("blocks:")
        print(r["blocks"][:1200])
    print(f"\n完整：{OUT}")


if __name__ == "__main__":
    asyncio.run(main())
