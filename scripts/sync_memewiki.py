#!/usr/bin/env python3
# scripts/sync_memewiki.py
"""从 cnmeme.wiki 公开 API 同步梗词库到本地 SQLite。

词库来源：cnmeme.wiki /api/v1/public/memes（dsh-memewiki 同源）。
运行时**不联网**；只有手动跑这个脚本才联网。

用法：
  python3 scripts/sync_memewiki.py --dry-run --pages 1 --max-new 2
  python3 scripts/sync_memewiki.py --no-existing       # 只补新词条
  python3 scripts/sync_memewiki.py                     # 增量更新
"""
from __future__ import annotations

import argparse
import html as _html
import json
import re
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

API = "https://cnmeme.wiki/api/v1/public/memes"
ROOT = Path(__file__).resolve().parent.parent
DB = Path(ROOT / "data" / "memewiki" / "memes.db")
UA = "qq-grok-bot-memewiki-sync"


def _inline(s: str) -> str:
    t = str(s or "").replace("<br>", "\n").replace("<br/>", "\n")
    t = re.sub(r"<[^>]+>", "", t)
    t = _html.unescape(t).replace("\u00a0", " ")
    return re.sub(r"[ \t]+\n", "\n", t).strip()


def _blocks(s: str) -> str:
    out = []
    for m in re.finditer(r"<(p|ul|ol|blockquote|pre)[^>]*>(.*?)</\1>",
                         str(s or ""), re.I | re.S):
        tag, body = m.group(1).lower(), m.group(2)
        if tag in ("ul", "ol"):
            items = [_inline(x).replace("\n", " ").strip()
                     for x in re.findall(r"<li[^>]*>(.*?)</li>", body, re.I | re.S)]
            items = [x for x in items if x]
            if items:
                out.append("\n".join("- " + x for x in items))
        elif tag == "blockquote":
            inner = _blocks(body) or _inline(body)
            if inner:
                out.append(inner)
        else:
            text = _inline(body)
            if text:
                out.append(text)
    return "\n\n".join(out)


def _sections(s: str):
    out = []
    for m in re.finditer(r"<h2[^>]*>(.*?)</h2>(.*?)(?=<h2|$)",
                         str(s or ""), re.I | re.S):
        title = _inline(m.group(1))
        body = _blocks(m.group(2)).strip()
        if title:
            out.append((title, body))
    return out


def _to_row(item: dict) -> dict:
    sec = dict(_sections(item.get("content_html") or ""))
    other = "\n\n".join(
        f"{k}\n{v}" if v else k
        for k, v in _sections(item.get("content_html") or "")
        if k not in ("来源", "用法"))
    tags = item.get("tags") or []
    aliases = item.get("aliases") or []
    return {
        "title": str(item.get("title") or "").strip(),
        "slug": str(item.get("slug") or item.get("title") or "").strip(),
        "tags": "、".join(map(str, tags)) if isinstance(tags, list) else str(tags),
        "usage": sec.get("用法", ""),
        "origin": sec.get("来源", ""),
        "other": other,
        "summary": str(item.get("summary") or ""),
        "aliases": ",".join(map(str, aliases)) if isinstance(aliases, list) else str(aliases),
    }


def _get(path: str, retries: int = 4):
    url = API + path
    last = None
    for i in range(retries):
        try:
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def _list(pages: int = 0):
    out, offset, page = [], 0, 0
    while True:
        data = _get(f"?limit=30&offset={offset}")
        items = data.get("items") or []
        out.extend(items)
        page += 1
        print(f"  列表 {page} 页 / {len(out)} 条", flush=True)
        if pages and page >= pages:
            break
        if not data.get("has_more") or not items:
            break
        offset += len(items)
        time.sleep(0.12)
    return out


def _detail(slug: str):
    data = _get("/" + quote(str(slug), safe=""))
    return data.get("item") if isinstance(data.get("item"), dict) else data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-existing", action="store_true", help="只补新词条")
    ap.add_argument("--pages", type=int, default=0, help="只翻前 N 页（测试）")
    ap.add_argument("--max-new", type=int, default=0, help="最多拉 N 条详情（测试）")
    args = ap.parse_args()

    if not DB.exists():
        print(f"没找到词库：{DB}", file=sys.stderr)
        return 1
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA busy_timeout=8000")
    local = {str(r[0]): str(r[1]) for r in
             conn.execute("SELECT title, slug FROM memes")}
    local_slugs = set(local.values())
    built = ""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
        built = str(row[0] or "") if row else ""
    except Exception:
        pass
    cutoff = 0
    if built:
        try:
            cutoff = datetime.fromisoformat(built.replace(" ", "T")).timestamp()
        except Exception:
            cutoff = 0
    print(f"本地 {len(local)} 条，上次构建 {built or '未知'}")

    site = _list(args.pages)
    print(f"站点公开 {len(site)} 条")
    new, changed = [], []
    for it in site:
        title = str(it.get("title") or "").strip()
        slug = str(it.get("slug") or title).strip()
        if not title:
            continue
        if title not in local and slug not in local_slugs:
            new.append(it)
        elif not args.no_existing and cutoff:
            try:
                up = datetime.fromisoformat(
                    str(it.get("updated_at") or "").replace("Z", "+00:00")).timestamp()
            except Exception:
                up = 0
            if up > cutoff:
                changed.append(it)
    target = new + changed
    if args.max_new:
        target = target[:args.max_new]
    print(f"新增 {len(new)}，需更新 {len(changed)}，本次拉 {len(target)} 条详情")
    if args.dry_run or not target:
        conn.close()
        return 0

    rows = []
    for i, it in enumerate(target, 1):
        try:
            rows.append(_to_row(_detail(it.get("slug") or it.get("title"))))
            print(f"  详情 {i}/{len(target)} {it.get('title')}", flush=True)
        except Exception as e:
            print(f"  跳过 {it.get('title')}: {e}", flush=True)
        time.sleep(0.12)
    if not rows:
        conn.close()
        return 0

    bak = DB.with_name(DB.name + ".bak-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, bak)
    print(f"备份：{bak}")
    for r in rows:
        old = conn.execute("SELECT aliases FROM memes WHERE title=?",
                           (r["title"],)).fetchone()
        aliases = r["aliases"] or (str(old[0]) if old and old[0] else "")
        conn.execute(
            "INSERT INTO memes(title,slug,tags,usage,origin,other,summary,aliases) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(title) DO UPDATE SET "
            "slug=excluded.slug,tags=excluded.tags,usage=excluded.usage,"
            "origin=excluded.origin,other=excluded.other,summary=excluded.summary,"
            "aliases=excluded.aliases",
            (r["title"], r["slug"], r["tags"], r["usage"], r["origin"],
             r["other"], r["summary"], aliases))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    n = conn.execute("SELECT count(*) FROM memes").fetchone()[0]
    # 只翻前 N 页的测试同步不要推进 built_at，否则其余页的更新会被跳过
    if not args.pages:
        conn.execute("INSERT INTO meta(key,value) VALUES('built_at',?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (now,))
    conn.execute("INSERT INTO meta(key,value) VALUES('count',?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
    conn.commit()
    conn.close()
    print(f"完成：{n} 条" + (f"，built_at={now}" if not args.pages else "（测试页，不推进 built_at）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
