#!/usr/bin/env python3
"""把历史记忆的「目录标题」从原话回填成一句「事」。

背景（用户 2026-12-01）：
  「这里记忆目录好像还是对话啊，不是我描述的事情概括类」
  以前 title 兜底成 text[:30]，目录里就是
  「苏晓霜：哈哈表姐你就承认吧 / 这是你之前的回复：…」这种聊天记录。
  新写入已经改成用流水线的事实摘要当 title（plugins/chat），
  但历史数据还是原话 —— 这个脚本用判读同款模型批量回填。

只改 title（目录显示），**不动 detail**（原话必须留着，P1 保留原貌）。
tokens 取「旧 token ∪ 新 title token」，所以原来能搜到的词不会丢。

用法（容器内，只读→写都走 memdb）：
  python scripts/backfill_memory_titles.py --days 7 --limit 300 --dry-run
  python scripts/backfill_memory_titles.py --days 7 --limit 300
  python scripts/backfill_memory_titles.py --all --limit 2000

环境：XAI_BASE_URL / XAI_API_KEY（和心情判读共用，走 services.mood_judge._base）
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services import memdb  # noqa: E402

BATCH = 8
PROMPT_HEAD = (
    "你是记忆整理员。下面每一条是「群友说的一句话 + 她的回复」。\n"
    "给每一条写一句**发生了什么**：第三人称、20 字内、只写事，\n"
    "不要复述原话、不要评价、不要写心情、不要用「我」。\n"
    "只输出 JSON 数组，条数和输入一致，例如：[\"他让我改口叫他表哥\",\"她在问我额度什么时候用完\"]"
)


def _client():
    from services import mood_judge
    base, key = mood_judge._base()
    if not base or not key:
        raise SystemExit("没配 XAI_BASE_URL / XAI_API_KEY，跑不了")
    return base.rstrip("/"), key


def _summarize_batch(base, key, rows):
    """一次概括一批；失败返回 []。"""
    import httpx

    lines = []
    for i, r in enumerate(rows, 1):
        d = str(r["detail"] or "").replace("\\n", " ")
        d = re.sub(r"\s+", " ", d)[:220]
        lines.append(f"{i}. {d}")
    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "你只输出 JSON 数组，不解释。"},
            {"role": "user", "content": PROMPT_HEAD + "\n\n" + "\n".join(lines)},
        ],
        "temperature": 0.2,
        "max_tokens": 60 * len(rows) + 40,
    }
    with httpx.Client(timeout=40.0) as c:
        r = c.post(f"{base}/chat/completions",
                   headers={"Authorization": f"Bearer {key}"}, json=payload)
        r.raise_for_status()
        data = r.json()
    txt = str((((data or {}).get("choices") or [{}])[0].get("message") or {})
              .get("content") or "").strip()
    txt = re.sub(r"^```(?:json)?|```$", "", txt, flags=re.M).strip()
    try:
        arr = json.loads(txt)
    except Exception:
        m = re.search(r"\[.*\]", txt, re.S)
        if not m:
            return []
        try:
            arr = json.loads(m.group(0))
        except Exception:
            return []
    if not isinstance(arr, list):
        return []
    out = []
    for x in arr:
        out.append(re.sub(r"\s+", " ", str(x or "")).strip("「」\"' ")[:40])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=7.0)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-chars", type=int, default=8,
                    help="detail 少于这个字数的不概括（纯招呼没信息量）")
    ap.add_argument("--source", default="auto",
                    help="auto / migrated / all（默认只回填新写入的 auto）")
    ap.add_argument("--like", default="",
                    help="只处理 detail 里包含这段字样的（如「这是你之前的回复」）")
    ap.add_argument("--newline", action="store_true",
                    help="只处理 title 脏的：带换行（旧格式「名字：原话\\n我：回复」）或超长")
    args = ap.parse_args()

    memdb.init()
    c = memdb._conn()
    since = 0.0 if args.all else time.time() - float(args.days) * 86400
    conds = ["status='active'", "kind='event'", "ts>=?"]
    qargs = [since]
    if str(args.source or "").lower() not in ("", "all"):
        conds.append("source=?")
        qargs.append(str(args.source))
    if args.like:
        conds.append("detail LIKE ?")
        qargs.append(f"%{args.like}%")
    # --newline 不用 SQL 条件：有些旧数据的换行是**字面量** "\n"（两个字符），
    # LIKE char(10) 匹配不到；下面在 Python 侧判。
    qargs.append(int(args.limit) if not args.newline else 5000)
    rows = c.execute(
        "SELECT id,ts,title,detail,tokens,mind,about_qq,kind,source FROM memories "
        "WHERE " + " AND ".join(conds) + " ORDER BY ts DESC LIMIT ?",
        tuple(qargs)).fetchall()
    if args.newline:
        def _dirty(t: str) -> bool:
            t = str(t or "")
            return "\n" in t or "\\n" in t or len(t) > 60
        rows = [r for r in rows if _dirty(r["title"])]
        rows = rows[:int(args.limit)]
    rows = [r for r in rows
            if len(str(r["detail"] or "").strip()) >= args.min_chars]
    print(f"[TITLE] 待回填 {len(rows)} 条"
          f"（{'全量' if args.all else f'近 {args.days:g} 天'}，limit={args.limit}）")
    if not rows:
        return

    base, key = _client()
    done = fail = 0
    for i in range(0, len(rows), BATCH):
        chunk = rows[i:i + BATCH]
        titles = _summarize_batch(base, key, chunk)
        if len(titles) != len(chunk):
            print(f"[TITLE] 第 {i // BATCH + 1} 批失败/条数不齐，跳过")
            fail += len(chunk)
            continue
        for r, t in zip(chunk, titles):
            if not t:
                fail += 1
                continue
            old_tok = set(str(r["tokens"] or "").split())
            new_tok = set(memdb.tokenize(t))
            toks = " ".join(sorted(old_tok | new_tok))
            print(f"  · {str(r['title'] or '')[:34]}  →  {t}")
            if args.dry_run:
                done += 1
                continue
            with memdb._LOCK:
                c.execute("UPDATE memories SET title=?, tokens=? WHERE id=?",
                          (t, toks, r["id"]))
                c.commit()
            done += 1
        time.sleep(0.2)
    print(f"[TITLE] 完成：更新 {done} 条，失败 {fail} 条"
          f"{'（dry-run，未写库）' if args.dry_run else ''}")


if __name__ == "__main__":
    main()
