#!/usr/bin/env python3
"""抽 20 个历史群聊场景，带 8 句上下文跑流水线 + 回复，打印所有块。

用法（容器内）：
  python scripts/eval_memewiki_20.py
输出：
  data/eval/memewiki_20_report.md   （完整块）
  data/eval/memewiki_20_report.jsonl
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import sys
from pathlib import Path

from services import group_scene, llm, memewiki, reply_pipeline

BOT_QQ = "100000010"
OUT_MD = Path("data/eval/memewiki_20_report.md")
OUT_JSON = Path("data/eval/memewiki_20_report.jsonl")
MAX_SCENES = 20
CONCURRENCY = 3
SKIP_RE = re.compile(r"^[/\\[【]")


def load_rows(days: int = 2):
    files = sorted(Path("data/dialogue").glob("*.jsonl"))[-days:]
    rows = []
    for f in files:
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if str(r.get("text") or "").strip():
                rows.append(r)
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    return rows


def candidates(rows):
    by_gid = {}
    for r in rows:
        by_gid.setdefault(str(r.get("gid") or ""), []).append(r)
    out, seen = [], set()
    for gid, seq in by_gid.items():
        for i, r in enumerate(seq):
            if str(r.get("kind") or "user") == "bot":
                continue
            text = str(r.get("text") or "").strip()
            if not (4 <= len(text) <= 80) or SKIP_RE.search(text):
                continue
            prev = [x for x in seq[max(0, i - 12):i]
                    if str(x.get("text") or "").strip()]
            if len(prev) < 6:
                continue
            key = (gid, text)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "gid": gid,
                "q": text,
                "qq": str(r.get("qq") or ""),
                "who": str(r.get("who") or r.get("name") or ""),
                "ts": float(r.get("ts") or 0),
                "ctx": prev[-8:],
                "meme_hit": [],
                # 先只按句式/长度打分；抽完 20 条再查梗，避免几万条全查库
                "score": (2 if re.search(r"[?？]|吗|梗|坤|豪|椰", text) else 0)
                         + (1 if len(text) <= 30 else 0),
            })
    return out


def pick(cands, n=MAX_SCENES):
    rng = random.Random(20261203)
    rng.shuffle(cands)
    # 每个群最多 4 条，避免 20 条全来自同一个群
    picked, per = [], {}
    for c in sorted(cands, key=lambda x: -x["score"]):
        gid = c["gid"]
        if per.get(gid, 0) >= 4:
            continue
        picked.append(c)
        per[gid] = per.get(gid, 0) + 1
        if len(picked) >= n:
            break
    return picked


def ctx_rows(sc):
    return [{"qq": str(r.get("qq") or ""),
             "who": str(r.get("who") or r.get("name") or ""),
             "text": str(r.get("text") or ""),
             "kind": str(r.get("kind") or "user")}
            for r in sc["ctx"]]


async def run_one(i, sc, sem):
    async with sem:
        gid = f"evalmw{i}"
        group_scene.replay(gid, ctx_rows(sc), bot_qq=BOT_QQ)
        ctx = group_scene.history_lines(gid, 8, width=140)
        key = f"group_{gid}"
        try:
            b = await reply_pipeline.build(
                session_key=key, gid=gid, text=sc["q"],
                speaker_qq=sc["qq"], speaker_name=sc["who"])
        except Exception as e:
            b = {"text": "", "stages": {"build": f"×{type(e).__name__}: {e}"}}
        try:
            reply, _ = await llm.call_llm(
                key, sc["q"], group_context=ctx,
                speaker_qq=sc["qq"], speaker_name=sc["who"],
                no_tools=True, no_library=True,
                staged_text=str(b.get("text") or ""),
                pipeline_trace=b)
        except Exception as e:
            reply = f"×{type(e).__name__}: {e}"
        return {
            "i": i,
            "gid": sc["gid"],
            "who": sc["who"],
            "qq": sc["qq"],
            "question": sc["q"],
            "meme_hit": sc["meme_hit"],
            "ctx": ctx,
            "stages": b.get("stages") or {},
            "blocks": str(b.get("text") or ""),
            "reply": str(reply or ""),
        }


async def main():
    rows = load_rows()
    cands = candidates(rows)
    picked = pick(cands)
    for sc in picked:
        sc["meme_hit"] = [h.get("title") for h in memewiki.scan(sc["q"])]
    print(f"候选 {len(cands)} 条，抽 {len(picked)} 条", flush=True)
    sem = asyncio.Semaphore(CONCURRENCY)
    results = await asyncio.gather(*[run_one(i, sc, sem)
                                    for i, sc in enumerate(picked, 1)])
    results.sort(key=lambda x: x["i"])

    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    with OUT_JSON.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    md = ["# 梗百科 20 场景核查", ""]
    for r in results:
        md += [f"## {r['i']}. {r['gid']} / {r['who']}", "",
               f"**问**：{r['question']}", "",
               f"**梗命中**：{r['meme_hit'] or '—'}", "",
               "**8 句上下文**：", "```text", *r["ctx"], "```", "",
               f"**回复**：{r['reply']}", "",
               f"**stages**：`{json.dumps(r['stages'], ensure_ascii=False)}`", "",
               "**所有块**：", "```text", r["blocks"] or "（空）", "```", ""]
    OUT_MD.write_text("\n".join(md), encoding="utf-8")

    for r in results:
        print("\n" + "=" * 72, flush=True)
        print(f"[{r['i']}] {r['gid']} / {r['who']}  问：{r['question']}")
        print("-- 8 句 --")
        for ln in r["ctx"]:
            print("  " + ln[:150])
        print(f"-- stages -- {json.dumps(r['stages'], ensure_ascii=False)}")
        print(f"-- 回复 -- {r['reply']}")
        print("-- 块（每块最多 500 字；完整见 report）--")
        cur = []
        for ln in (r["blocks"] or "").splitlines():
            if ln.startswith("▍") and cur:
                print("\n".join(cur)[:500])
                cur = [ln]
            else:
                cur.append(ln)
        if cur:
            print("\n".join(cur)[:500])
    print(f"\n完整报告：{OUT_MD}\nJSONL：{OUT_JSON}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
