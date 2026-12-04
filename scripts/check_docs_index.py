#!/usr/bin/env python3
"""文档索引检查：docs/*.md 必须出现在 docs/README.md。

只检查 docs/ 根目录，不递归 archive/；README 自己除外。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
INDEX = DOCS / "README.md"


def main() -> int:
    if not INDEX.exists():
        print("❌ 缺少 docs/README.md")
        return 1
    text = INDEX.read_text(encoding="utf-8", errors="ignore")
    files = sorted(p.name for p in DOCS.glob("*.md") if p.name != "README.md")
    missing = [f for f in files if f not in text]
    print("=" * 66)
    print("文档索引检查  docs/*.md → docs/README.md")
    print("=" * 66)
    print("文档 %d 篇｜已登记 %d｜缺失 %d"
          % (len(files), len(files) - len(missing), len(missing)))
    if missing:
        print("❌ 以下文档没有进 docs/README.md：")
        for f in missing:
            print("   - %s" % f)
        print("把文件加进 docs/README.md 的对应分组，或明确归档到 docs/archive/。")
        return 1
    print("✅ 所有 docs/*.md 都已登记")
    return 0


if __name__ == "__main__":
    sys.exit(main())
