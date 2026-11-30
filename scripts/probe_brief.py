#!/usr/bin/env python3
"""段压缩背景 → 流水线集成探针（2026-11-30）。

整条 reply_pipeline.build 跑一遍：把外呼全部关掉/打桩，只验证
「主路 0 命中 → 用上一段 brief 补背景 → prompt 标注旧背景、不许主动提」。
用法（容器内、断网）：
    docker run --rm --network none -v /tmp/simroot:/app -w /app <image> \
        python scripts/probe_brief.py
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORK = ROOT / "data" / "_probe_brief"
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True, exist_ok=True)
os.environ["MEMORY_BACKEND"] = "sqlite"
os.environ["MEMORY_DB"] = str(WORK / "memory.db")

import nonebot

nonebot.init()

from services import (memdb, memory_v2, mood_judge, profiles, reply_pipeline,
                      segments)

FAILS: list = []


def check(name, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" → {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


async def main() -> int:
    # 临时档案 + 一条 20 天前的旧事；当前题面故意和它没有任何词重合，
    # 它也不能靠「最近兜底」混进主路 top4 → 只有 brief 那一路能捞到。
    d = WORK / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    profiles.PROFILE_DIR = d
    old_id = memdb.remember(text="小时候养过一只猫，叫豆豆", about_qq="111",
                            valence=0.0, salience=0.1, importance=0.3)
    c = memdb._conn()
    c.execute("UPDATE memories SET ts=? WHERE id=?",
              (time.time() - 20 * 86400, old_id))
    c.commit()
    for i in range(6):
        memdb.remember(text=f"今天随便聊的第{i}句", about_qq="111",
                       valence=0.0, salience=0.1, importance=0.3)

    segments.add_processed("group_bg", "整段原文", brief="小时候 猫 她回：记得")

    async def _no_summary(*a, **k):
        return ""

    mood_judge.summarize = _no_summary      # 总结这一步不发模型
    reply_pipeline._want_library = lambda text: False   # 图书馆不查

    # 前提校验：短题面确实 0 真命中（只有最近兜底），否则“补背景”不成立
    _probe_h = memory_v2.recall("哔哩哔哩", limit=4, speaker_qq="111",
                                mark_hit=False)
    check("前提：短题面没有真命中（只有兜底）",
          bool(_probe_h) and not any(x.get("matched") for x in _probe_h),
          f"{len(_probe_h)} 条兜底")

    t0 = time.monotonic()
    pl = await reply_pipeline.build(
        session_key="group_bg", gid="", text="哔哩哔哩",
        speaker_qq="111", speaker_name="小明")
    body = str(pl.get("text") or "")
    check("流水线：短题面走段压缩补背景", "旧背景" in body,
          f"{len(body)} 字｜{time.monotonic() - t0:.1f}s")
    check("流水线：背景检索确实捞到旧事", "豆豆" in body,
          body.split("记忆")[-1][:80])
    check("流水线：prompt 明说别主动提",
          "不要主动提起" in body and "对方提起再接" in body)
    check("流水线：状态里有记忆块", pl.get("stages", {}).get("记忆") not in (None, "0"),
          str(pl.get("stages", {}).get("记忆")))

    print("\nBRIEF_PROBE_FAILS", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
