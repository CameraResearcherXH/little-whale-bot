#!/usr/bin/env python3
"""给协议上线前写的自造工具补 keywords（2026-11-30）。

旧 meta 只有 name/description，工具 RAG 只能靠描述词打分，像 mytool_weather
（「查某个城市的天气」）遇到「明天北京天气怎么样」会被 web_fetch 挤下去。
这里只补缺失的 keywords，不覆盖已有的；补完需重启 bot（启动时 _scan_and_restore
才会带新 keywords 重新注册）。幂等，可重复跑。

用法：docker exec qq-grok-bot python /app/scripts/backfill_self_tools_keywords.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "data" / "self_tools" / "tools"

KEYWORDS = {
    "weather": "天气 气温 下雨 下雪 预报 冷 热 风力",
    "fetch_page": "网页 链接 正文 抓取 看看 打开",
    "fetch_url": "网址 链接 请求 状态码 GET",
    "filebox": "记事 笔记 存文件 查看文件 删除文件 盒子",
    "findfile": "找文件 文件在哪 搜索文件 定位",
    "recentfiles": "最近改动 新文件 下载到哪 最近文件",
    "readdir": "目录 文件列表 工程结构 看目录",
    "gitpeek": "github 仓库 源码 代码库 看一眼",
    "netprobe": "网络 端口 连通 探测 解析",
    "ricelog": "饭团 吃饭 记账 碗 吃了什么",
    "fetch_ai_test": "测试题 答题 ai 测试 题库",
}


def main() -> int:
    n = 0
    for py in sorted(TOOLS_DIR.glob("*.meta.json")):
        name = py.name.removesuffix(".meta.json")
        kw = KEYWORDS.get(name)
        if not kw:
            continue
        try:
            meta = json.loads(py.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"SKIP {name}: {type(e).__name__}: {e}")
            continue
        if str(meta.get("keywords") or "").strip():
            print(f"KEEP {name}")
            continue
        meta["keywords"] = kw
        py.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"KW+ {name}")
        n += 1
    print("BACKFILL_DONE", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
