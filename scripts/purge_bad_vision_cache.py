#!/usr/bin/env python3
"""清掉识图缓存里「desc 只有一个标记词」的坏条目（2026-12-02）。

背景
----
qwen3-vl-plus 对 **GIF 网格图** 经常丢掉「标记：」「类型：」前缀，输出变成：

    正常
    表情包
    蓝发女仆装少女从托腮沉思→歪头疑惑→…
    无
    不确定

旧 `parse_structured()` 的兜底把第一行「正常」当成了画面描述 →
`desc = "正常"` → 上下文写成 `[图片] 正常` → 她以为发图的人说了「正常」，
回复里反复提「正常」（用户 2026-12-02：「我翻上下文都没有这个词」）。
线上实测：247 个动图缓存里 119 个（48%）是这种坏条目。

解析已经修了（`vision_verify.is_marker_only`），但**老缓存还会被命中**，
所以要把它们清掉（清掉后下次同一张图会重新识别）。

用法
----
    python scripts/purge_bad_vision_cache.py            # 只统计，不删
    python scripts/purge_bad_vision_cache.py --apply    # 真删（先备份到 data/vision_cache.bad.json）
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "vision_cache.json"
BACKUP = ROOT / "data" / "vision_cache.bad.json"


def main() -> int:
    apply = "--apply" in sys.argv
    if not CACHE.exists():
        print(f"没有缓存文件：{CACHE}")
        return 0

    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"读缓存失败：{type(e).__name__}: {e}")
        return 1
    if not isinstance(cache, dict):
        print("缓存格式不对（不是 dict）")
        return 1

    sys.path.insert(0, str(ROOT))
    from services.vision_verify import is_marker_only

    bad = {k: v for k, v in cache.items()
           if isinstance(v, dict) and is_marker_only(v.get("desc"))}
    print(f"缓存条目 {len(cache)}，其中坏条目（desc 是标记词）{len(bad)}")
    for k, v in list(bad.items())[:10]:
        print(f"  · {k} → desc={v.get('desc')!r} "
              f"kind={v.get('kind')!r} ts={v.get('ts')}")

    if not bad:
        return 0
    if not apply:
        print("\n（只统计，没动文件；要真删加 --apply）")
        return 0

    BACKUP.write_text(json.dumps(bad, ensure_ascii=False, indent=1), encoding="utf-8")
    for k in bad:
        cache.pop(k, None)

    tmp = CACHE.with_name(CACHE.name + ".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, CACHE)
    print(f"\n已删除 {len(bad)} 条，剩 {len(cache)} 条；备份在 {BACKUP}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
