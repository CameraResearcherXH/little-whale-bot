#!/usr/bin/env python3
"""用 LLM 给 style_packs 的回复语料重打 scene/tone/style 标签。

为什么需要：
  第一版是规则打标，会把「急什么，整首得慢慢来」标成安慰、把「就这一句」
  标成梗。用户 2026-12-03：「语义应该 LLM 来挑」。
  这个脚本离线跑，不占在线延迟；跑完 style_packs 直接读新标签。

用法：
  python scripts/retag_style_packs.py --limit 60      # 先试 60 条
  python scripts/retag_style_packs.py                 # 全量
  python scripts/retag_style_packs.py --dry-run       # 只打印，不写
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services import providers  # noqa: E402

FILE = Path("data/style_packs/bot.jsonl")

_SYS = "你是说话风格标注员，只做标注，不聊天，只输出 JSON。"
_PROMPT = """给下面每条回复打标签，严格输出 JSON 数组，不要解释、不要 markdown。

字段：
- scene：问 / 接梗 / 安慰 / 吐槽 / 随口（挑一个）
- tone：短 / 软 / 冲 / 阴阳 / 自然（挑一个）
- style：可爱 / 傲娇 / 温柔 / 毒舌 / 凡尔赛 / 梗 / 雌小鬼 / 普通（挑一个）
- quality：0~1，短、自然、像真人说话的给高分；解释腔/书面语/系统残留给低分

判断原则：
- 安慰：在哄人、让对方别急/别难过；
- 吐槽：在怼、阴阳、损人，但不带脏话；
- 接梗：在接群里的梗、复读、抽象话；
- 问：主要在提问；
- 其余随口。
- style 必须和语气一致：温柔=软，毒舌/傲娇=冲，梗=阴阳，凡尔赛=自然。

待标注（每行 `编号|文本`）：
%s

只输出：[{"i":0,"scene":"","tone":"","style":"","quality":0.0}, ...]
"""


def _parse(s: str) -> list:
    s = str(s or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s.split("\n", 1)[-1]
    try:
        data = json.loads(s)
        return data if isinstance(data, list) else []
    except Exception:
        i, j = s.find("["), s.rfind("]")
        if i >= 0 and j > i:
            try:
                data = json.loads(s[i:j + 1])
                return data if isinstance(data, list) else []
            except Exception:
                return []
    return []


async def retag(limit: int = 0, batch: int = 20, dry: bool = False) -> int:
    p = providers.resolve("expression")
    base = str(p.get("base_url") or "").rstrip("/")
    key = str(p.get("api_key") or "")
    model = str(p.get("model") or "")
    if not base or not key:
        print("❌ expression provider 没配 base_url/api_key")
        return 0

    rows = []
    for line in FILE.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            if isinstance(r, dict) and str(r.get("t") or "").strip():
                rows.append(r)
        except Exception:
            continue
    if limit > 0:
        rows = rows[:limit]
    print(f"待标注 {len(rows)} 条｜batch={batch}｜model={model}")

    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    changed = 0
    for start in range(0, len(rows), batch):
        chunk = rows[start:start + batch]
        lines = "\n".join(f"{i}|{str(r.get('t') or '')[:60]}"
                          for i, r in enumerate(chunk))
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": _SYS},
                {"role": "user", "content": _PROMPT % lines},
            ],
            "temperature": 0.2,
            **providers.call_tokens("expression", 1600),
        }
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(f"{base}/chat/completions",
                                         headers=headers, json=payload)
                resp.raise_for_status()
                content = (resp.json().get("choices") or [{}])[0].get(
                    "message", {}).get("content") or ""
        except Exception as e:
            print(f"  × 批次 {start}-{start + len(chunk)} 失败：{type(e).__name__}: {e}")
            continue
        tags = _parse(content)
        for item in tags:
            try:
                i = int(item.get("i"))
                if not (0 <= i < len(chunk)):
                    continue
                r = chunk[i]
                for k in ("scene", "tone", "style"):
                    v = str(item.get(k) or "").strip()
                    if v:
                        r[k] = v[:8]
                q = item.get("quality")
                if q is not None:
                    r["quality"] = round(max(0.0, min(1.0, float(q))), 2)
                r["retag_at"] = round(time.time(), 1)
                changed += 1
            except Exception:
                continue
        print(f"  ✓ {start + len(chunk)}/{len(rows)}")
        time.sleep(0.2)

    if dry:
        print(f"dry-run：解析到 {changed} 条标签，不写文件")
        return changed
    FILE.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")
    print(f"写入 {FILE}：{len(rows)} 条，更新 {changed} 条")
    return changed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    import asyncio
    asyncio.run(retag(limit=args.limit, batch=args.batch, dry=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
