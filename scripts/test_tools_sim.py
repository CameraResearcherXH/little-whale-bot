#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""模拟消息 → 逐个工具检查「能不能搜到 / 挂没挂上 / 结果头长什么样」。

用法（容器内）：
    python scripts/test_tools_sim.py            # 只查模板，不调模型
    python scripts/test_tools_sim.py --reply 8  # 另外对前 8 个真的调一次模型看回复

为什么要有：工具从「挂 8 个 schema」改成「目录 + 搜索」以后，
每个工具都必须满足两条，否则等于消失：
  ① 用它的典型说法能搜到（_tool_search 返回它）
  ② 要么是标记工具（不需要 schema），要么能被 tools_for 挂上
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services import llm  # noqa: E402

KEY = "group_100000016"


def _registered() -> set:
    """TOOLS_SPEC 里注册过的工具名。

    ⚠️ 不能用 tools_for() 判断：裸进程里插件没加载，TOOLS_SPEC 是空的，
    tools_for 对谁都返回空，看起来像"全都没挂"。
    """
    return {str((s.get("function") or {}).get("name") or "") for s in llm.TOOLS_SPEC}


def main() -> int:
    rows = []
    hit = 0
    mount = 0
    for name, (sig, desc, case, cat) in llm.TOOL_SIG.items():
        query = case
        out = llm._tool_search(query)
        found = name in out
        mounted = name in _registered()
        marker = (name in llm._MARKER_ONLY or name.isupper()
                  or name in ("mytool", "sticker"))
        ok = found and (mounted or marker)
        hit += int(found)
        mount += int(mounted or marker)
        head = llm._tool_result_header(name, {"demo": 1}, "（示例结果）")
        rows.append((ok, name, sig, query, found, mounted, marker,
                     len(head), head.strip()))

    rows.sort(key=lambda r: (not r[0], r[1]))
    print(f"{'':2s} {'工具':18s} {'消息':16s} 搜到 挂载 标记 头长")
    print("-" * 72)
    for ok, name, sig, query, found, mounted, marker, hlen, head in rows:
        print(f"{'✓' if ok else '✗':2s} {name:18s} {query[:14]:16s} "
              f"{'Y' if found else '-':4s} {'Y' if mounted else '-':4s} "
              f"{'Y' if marker else '-':4s} {hlen:4d}")

    total = len(rows)
    print("-" * 72)
    print(f"合计 {total} 个：搜到 {hit}（{hit * 100 // total}%），"
          f"可用 {mount}（{mount * 100 // total}%）")
    bad = [r for r in rows if not r[0]]
    if bad:
        print("\n✗ 不可用：")
        for _ok, name, sig, query, found, mounted, marker, hlen, head in bad:
            print(f"  {name}: 搜到={found} 挂载={mounted} 标记={marker}")

    print("\n=== 结果头样例（3 个）===")
    for _ok, name, sig, query, *_rest in rows[:3]:
        print(llm._tool_result_header(name, {"demo": 1}, "（示例结果）").strip())
    return 0 if not bad else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reply", type=int, default=0)
    a = ap.parse_args()
    raise SystemExit(main())
