#!/usr/bin/env python3
# scripts/diag_tarot.py
"""塔罗牌 / 今日总结 现场诊断。

用法：
    docker logs --since 2h qq-grok-bot > /tmp/bot.log 2>&1
    python3 scripts/diag_tarot.py --log /tmp/bot.log

它看：
  · 这轮到底挂了哪些工具（tarot_draw / tarot_today 在不在）
  · 模型有没有请求 tarot_draw / tarot_today
  · 帮别人抽时 _resolve_qq 有没有认不出
  · 牌面图 / 总结卡片有没有进待发
  · 发送时有没有补牌义 / 失败
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIPELINE = ROOT / "data" / "pipeline_last.json"

KEYS = (
    "[TAROT]", "tarot_draw", "tarot_today",
    "[TOOL]", "[TOOLS]", "[SEND-TOOL]",
    "没认出", "塔罗总结", "今日塔罗",
)


def scan_log(path: Path, tail: int = 20000) -> tuple[list[str], Counter]:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception as e:
        print(f"读不到日志：{path}（{type(e).__name__}: {e}）")
        return [], Counter()
    lines = lines[-tail:]
    hits, cnt = [], Counter()
    for line in lines:
        if any(k in line for k in KEYS):
            hits.append(line)
            if "tarot_draw" in line:
                cnt["tarot_draw"] += 1
            if "tarot_today" in line:
                cnt["tarot_today"] += 1
            if "[TAROT]" in line:
                cnt["[TAROT]"] += 1
            if "[SEND-TOOL]" in line:
                cnt["[SEND-TOOL]"] += 1
            if "没认出" in line:
                cnt["没认出"] += 1
    return hits, cnt


def show_pipeline() -> None:
    if not PIPELINE.exists():
        print(f"\n没有 {PIPELINE}（还没跑过回复）")
        return
    try:
        data = json.loads(PIPELINE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"\n读不到 pipeline_last.json：{type(e).__name__}: {e}")
        return
    print("\n== 最近一轮的工具挂载 ==")
    for key, rec in list(data.items())[-6:]:
        if not isinstance(rec, dict):
            continue
        tools = [str(x) for x in (rec.get("tools") or [])]
        blocks = rec.get("blocks") or []
        print(f"\n{key}")
        print(f"  tools({len(tools)}): {', '.join(tools) or '无'}")
        print(f"  tarot_draw : {'在' if 'tarot_draw' in tools else '不在'}")
        print(f"  tarot_today: {'在' if 'tarot_today' in tools else '不在'}")
        if blocks:
            print(f"  blocks: {', '.join(str(x) for x in blocks[:12])}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default="/tmp/bot.log")
    ap.add_argument("--tail", type=int, default=20000)
    ap.add_argument("--full", action="store_true", help="打印全部命中行")
    args = ap.parse_args()

    path = Path(args.log)
    hits, cnt = scan_log(path, tail=args.tail)
    print("=" * 72)
    print(f"  塔罗诊断：{path}")
    print("=" * 72)
    print(f"命中行：{len(hits)}")
    for k, v in cnt.most_common():
        print(f"  {k}: {v}")

    show_pipeline()

    print("\n== 最近命中 ==")
    show = hits if args.full else hits[-80:]
    for line in show:
        print(line)
    if not hits:
        print("（没有塔罗相关日志；可能没触发，或日志不在这台机器）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
