#!/usr/bin/env python3
# scripts/clean_data_temp.py
"""清理 data/ 下的临时产物（**不动**表情包 / 档案 / 记忆 / 三方插件资源）。

为什么要有（2026-12-05 用户）：
    「磁盘清理可以看看 data 下除了表情包、记忆档案三方插件资源文件，
      是不是还有很多临时文件没清理」
实测线上：temp_audio 546MB（95 个，最老 11-06）、images 103MB（2569 张）、
temp 46MB、uploads 29MB、llm_trace 84MB —— 全都是只增不减，
没有任何清理机制，盘就是这么被吃满的（12-04 曾 100%，发图全超时）。

用法：
    python3 scripts/clean_data_temp.py                 # 只看（dry-run，默认）
    python3 scripts/clean_data_temp.py --yes           # 真删
    python3 scripts/clean_data_temp.py --days-scale 0.2 --yes   # 阈值打 2 折（测试）

规则：
  · 只删**文件**，不删目录结构；空的子目录顺手清掉；
  · TTL 按目录给（见 TTL_DAYS），文件 mtime 超过 TTL 才删；
  · 白名单之外一律不碰 —— 表情库、人物档案、记忆库、三方资源都不在扫描范围。
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# 目录 → 保留天数（相对 data/）。**只放临时产物**，资源目录不要往里加。
TTL_DAYS = {
    "temp": 2,          # petpet 成品 / sticker_out 瘦身图 / pixiv 临时图
    "temp_img": 2,      # 识图时落盘的临时图
    "temp_audio": 2,    # 翻唱 / TTS 成品（单个十几 MB，涨得最快）
    "images": 7,        # 收到的图（识图/look_image 用，过期就没人再问）
    "uploads": 30,      # 用户上传的文件（doc_read），留久一点
    "llm_trace": 7,     # LLM 调用 trace（排查用）
    "diag": 14,         # 每日诊断 jsonl
}

# 明确**不碰**的目录（写在这里是给读代码的人看的，扫描本来也不会进去）
KEEP = ("stickers", "profiles", "memory", "memory.db", "memes", "petpet",
        "jinriyunshi", "tarot", "gspanel", "style_packs", "ocr", "vendor")


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f}"


def scan(days_scale: float = 1.0) -> list:
    """返回 [(rel, ttl, 待删文件数, 待删字节数)]，不删任何东西。"""
    rows = []
    now = time.time()
    for rel, ttl in TTL_DAYS.items():
        d = DATA / rel
        if not d.is_dir():
            continue
        cutoff = now - ttl * 86400 * max(0.01, days_scale)
        n = 0
        size = 0
        for p in d.rglob("*"):
            if not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                n += 1
                size += st.st_size
        rows.append((rel, ttl, n, size))
    return rows


def clean(rows: list, days_scale: float = 1.0) -> tuple:
    """按 scan 的结果真删。返回 (删除数, 释放字节)。"""
    now = time.time()
    deleted = 0
    freed = 0
    for rel, ttl, _n, _size in rows:
        d = DATA / rel
        if not d.is_dir():
            continue
        cutoff = now - ttl * 86400 * max(0.01, days_scale)
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime >= cutoff:
                continue
            try:
                p.unlink()
                deleted += 1
                freed += st.st_size
            except OSError:
                continue
        # 顺手清空目录（自底向上，空的才删）
        for sub in sorted(d.rglob("*"), reverse=True):
            if sub.is_dir():
                try:
                    sub.rmdir()
                except OSError:
                    pass
    return deleted, freed


def main() -> int:
    ap = argparse.ArgumentParser(description="清理 data/ 下的临时文件（默认只看）")
    ap.add_argument("--yes", action="store_true", help="真删（不加就是 dry-run）")
    ap.add_argument("--days-scale", type=float, default=1.0,
                    help="TTL 缩放系数（0.2 = 阈值打 2 折，方便测试）")
    args = ap.parse_args()

    rows = scan(args.days_scale)
    if not rows:
        print("data/ 下没有配置里的临时目录")
        return 0

    total_n = sum(r[2] for r in rows)
    total_size = sum(r[3] for r in rows)
    print(f"{'目录':<12}{'TTL':>5}{'待删文件':>10}{'占用':>12}")
    for rel, ttl, n, size in rows:
        print(f"{rel:<12}{ttl:>4}d{n:>10}{_mb(size) + ' MB':>12}")
    print(f"{'合计':<12}{'':>5}{total_n:>10}{_mb(total_size) + ' MB':>12}")

    if not args.yes:
        print("\n（dry-run：什么都没删。要真删加 --yes）")
        return 0

    deleted, freed = clean(rows, args.days_scale)
    print(f"\n已删除 {deleted} 个文件，释放 {_mb(freed)} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
