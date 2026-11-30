#!/usr/bin/env python3
# scripts/import_foreign_chat.py
"""把从 AstrBot / MaiBot / 其它框架导出的聊天记录，灌成本项目的对话流水。

落盘格式与 `services/dialogue_log.py` 完全一致：`data/dialogue/YYYY-MM-DD.jsonl`，
所以导入后她就能用现有的「上下文 / 记忆回填 / 周报」链路读到这些旧聊天。

支持的输入：
  · .jsonl  每行一个对象（字段名见下）
  · .json   数组，或 {"messages": [...]}
  · .txt    每行「时间 昵称: 内容」/「昵称: 内容」

字段识别（大小写不敏感，命中一个就用）：
  时间 ts / time / timestamp / date / create_time
  文本 text / content / msg / message
  昵称 who / name / nickname / sender / user
  QQ   qq / user_id / uid / sender_id

用法：
    # 先看能读多少条（不写文件）
    python scripts/import_foreign_chat.py --src astrbot_export.json --gid 123456 --bot-names 小鲸鱼

    # 确认后写入
    python scripts/import_foreign_chat.py --src astrbot_export.json --gid 123456 \
        --bot-names 小鲸鱼 --write
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIA_DIR = ROOT / "data" / "dialogue"

TEXT_KEYS = ("text", "content", "msg", "message")
WHO_KEYS = ("who", "name", "nickname", "sender", "user", "speaker")
QQ_KEYS = ("qq", "user_id", "uid", "sender_id", "from")
TS_KEYS = ("ts", "time", "timestamp", "date", "create_time", "datetime")

_TXT_LINE = re.compile(
    r"^(?:(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s+)?"
    r"(?P<who>[^:：]{1,40})[:：]\s*(?P<text>.+)$")


def _pick(d: dict, keys, default=""):
    lower = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k in lower and lower[k] not in (None, ""):
            return lower[k]
    return default


def _parse_ts(v) -> float:
    if isinstance(v, (int, float)):
        v = float(v)
        return v / 1000.0 if v > 1e12 else v
    s = str(v or "").strip()
    if not s:
        return time.time()
    try:
        return float(s)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M:%S%z", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return time.time()


def _rows_from_json(obj):
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    if isinstance(obj, dict):
        for key in ("messages", "data", "items", "records", "history"):
            if isinstance(obj.get(key), list):
                return [r for r in obj[key] if isinstance(r, dict)]
    return []


def _rows_from_txt(text: str):
    out = []
    for line in text.splitlines():
        m = _TXT_LINE.match(line.strip())
        if m:
            out.append({"ts": m.group("ts") or "", "who": m.group("who"),
                        "text": m.group("text")})
    return out


def load_rows(src: Path):
    raw = src.read_text(encoding="utf-8", errors="ignore")
    if src.suffix.lower() == ".txt":
        return _rows_from_txt(raw)
    if src.suffix.lower() == ".jsonl":
        rows = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
        return rows
    return _rows_from_json(json.loads(raw))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="导出的聊天记录文件")
    ap.add_argument("--gid", default="imported", help="写进哪个会话（建议填原群号）")
    ap.add_argument("--bot-names", default="", help="这些昵称的消息标成 kind=bot，逗号分隔")
    ap.add_argument("--default-qq", default="0")
    ap.add_argument("--write", action="store_true", help="真正写入（默认 dry-run）")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.exists():
        print(f"文件不存在: {src}")
        return 2
    rows = load_rows(src)
    if not rows:
        print("没解析出任何消息；请确认导出格式（字段名见脚本头注释）")
        return 2

    bot_names = {n.strip() for n in args.bot_names.split(",") if n.strip()}
    recs, skipped = [], 0
    for r in rows:
        text = str(_pick(r, TEXT_KEYS)).strip()
        if not text:
            skipped += 1
            continue
        who = str(_pick(r, WHO_KEYS, "unknown"))[:40]
        qq = str(_pick(r, QQ_KEYS, args.default_qq))
        ts = _parse_ts(_pick(r, TS_KEYS))
        recs.append({
            "ts": ts,
            "gid": str(args.gid),
            "who": who,
            "qq": qq,
            "kind": "bot" if who in bot_names else "user",
            "text": text[:1000],
        })

    by_day: dict[str, list] = {}
    for rec in recs:
        day = time.strftime("%Y-%m-%d", time.localtime(rec["ts"]))
        by_day.setdefault(day, []).append(rec)

    print(f"解析 {len(rows)} 条，可用 {len(recs)} 条，跳过空文本 {skipped} 条")
    for day in sorted(by_day):
        print(f"  {day}: {len(by_day[day])} 条 → data/dialogue/{day}.jsonl")
    print("最早", time.strftime("%Y-%m-%d %H:%M", time.localtime(min(r['ts'] for r in recs))),
          "最晚", time.strftime("%Y-%m-%d %H:%M", time.localtime(max(r['ts'] for r in recs))))

    if not args.write:
        print("\ndry-run：没有写文件。确认后加 --write。")
        return 0

    DIA_DIR.mkdir(parents=True, exist_ok=True)
    for day, items in by_day.items():
        path = DIA_DIR / f"{day}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            for rec in sorted(items, key=lambda x: x["ts"]):
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"\n已写入 {len(by_day)} 个文件，共 {len(recs)} 条 → {DIA_DIR}")
    print("提示：旧于 MEMORY 保留期的部分，之后可跑 scripts/archive_migrate.py 归档。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
