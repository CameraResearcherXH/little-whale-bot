#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""称呼问答回放：从档案里取所有有「称呼」的用户，逐个问
  · 称呼是谁（老大是谁）
  · QQ 号是谁（100000003 是谁）
  · QQ 昵称是谁（阿明是谁）
走真实聊天管线（@ 她），假 Bot 拦截发送，自动判分并写报告。

用法（容器内，先建沙箱 /tmp/replay_app）：
  docker exec -w /tmp/replay_app qq-grok-bot python /app/scripts/replay_profile_quiz.py
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_closed_loop as R  # noqa: E402

CLEAN = re.compile(r"[\u2066-\u2069\u200b-\u200f]")
FAIL_RE = re.compile(r"不知道|不认识|不清楚|没印象|谁啊|谁呀|哪位|不认得|没听过|不熟")


def _clean(s: str) -> str:
    return CLEAN.sub("", str(s or "")).strip()


def _load_quiz(sandbox: Path, limit: int):
    users = []
    for f in sorted((sandbox / "data/profiles").glob("*_profile.json")):
        try:
            p = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        qq = str(p.get("qq") or f.name.split("_")[0])
        call = _clean(p.get("call_name"))
        nick = _clean(p.get("nickname"))
        aliases = [_clean(a) for a in (p.get("aliases") or []) if _clean(a)]
        if not call:
            continue
        users.append({"qq": qq, "call": call, "nick": nick, "aliases": aliases})
    users = users[:limit] if limit else users
    qs = []
    for u in users:
        qs.append(("call", u, f"{u['call']}是谁"))
        qs.append(("qq", u, f"{u['qq']}是谁"))
        if u["nick"]:
            qs.append(("nick", u, f"{u['nick']}是谁"))
    return users, qs


def _grade(kind: str, u: dict, reply: str):
    """答对 = 说出了一个「区别于被问标签」的身份词（昵称/QQ/其他别名/称呼）。"""
    text = _clean(reply)
    if not text:
        return False, "无文字回复"
    if FAIL_RE.search(text):
        return False, "明确不知道"
    asked = {"call": u["call"], "qq": u["qq"], "nick": u["nick"]}[kind]
    others = {u["call"], u["nick"], u["qq"], *u["aliases"]} - {asked, ""}
    for tok in others:
        if len(tok) >= 2 and tok in text:
            return True, f"命中「{tok}」"
    return False, "未说出身份"


async def _ask(bot, ev, rec_mark: int, off: int, args):
    from nonebot.message import handle_event

    err = ""
    try:
        await asyncio.wait_for(handle_event(bot, ev), timeout=args.timeout)
    except asyncio.TimeoutError:
        err = "timeout"
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    waited = quiet = 0.0
    last_size = off
    saw_llm = False
    while not R.REC.sends[rec_mark:] and waited < args.wait_reply:
        await asyncio.sleep(0.5)
        waited += 0.5
        p = R._diag_path()
        size = p.stat().st_size if p.exists() else last_size
        if size != last_size:
            last_size = size
            quiet = 0.0
            if b'"kind": "prompt"' in p.read_bytes()[-65536:]:
                saw_llm = True
        else:
            quiet += 0.5
        if not saw_llm and quiet >= 8.0:
            break
    await asyncio.sleep(args.settle)
    dnew, off = R._read_new(off)
    sends = R.REC.sends[rec_mark:]
    reply = R._sent_text(sends[0]) if sends else ""
    return err, reply, len(sends), dnew, off


async def _main(args) -> int:
    sandbox = R._prep_env(args)
    self_id = args.self_id
    sid = sandbox / "data/self_id.json"
    if sid.exists():
        try:
            d = json.loads(sid.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d = d.get("self_id") or (d.get("accounts") or [""])[0]
            if d:
                self_id = str(d)
        except Exception:
            pass
    sender = str(os.getenv("OWNER_QQ") or "100000009").split(",")[0].strip()
    users, quiz = _load_quiz(sandbox, args.limit)
    print(f"有称呼的用户 {len(users)} 个，问题 {len(quiz)} 条（sender={sender[:3]}***）")

    import nonebot
    nonebot.init()
    driver = nonebot.get_driver()
    ReplayAdapter, ReplayBot = R._make_bot_classes()
    driver.register_adapter(ReplayAdapter)
    nonebot.load_plugin("plugins.chat")
    try:
        nonebot.load_plugin("plugins.tool_dispatcher")
        from plugins.tool_dispatcher import STATUS as _TS
        _TS["last_heartbeat"] = time.time()
        _TS["caps"] = {"audio_separation", "cover", "draw", "probe", "reflection",
                       "rvc", "rvc_mix", "split", "tts"}
    except Exception:
        pass

    bot = ReplayBot(ReplayAdapter(driver), self_id)
    off = R._diag_path().stat().st_size if R._diag_path().exists() else 0
    results = []
    for i, (kind, u, q) in enumerate(quiz, 1):
        text = f"@{args.bot_name}({self_id}) {q}"
        rec = {"_text": text, "gid": args.gid, "qq": sender,
               "who": f"主人({sender})", "ts": time.time()}
        ev = R._build_event(rec, self_id, 910000 + i)
        mark = len(R.REC.sends)
        t0 = time.time()
        err, reply, n, dnew, off = await _ask(bot, ev, mark, off, args)
        ok, why = _grade(kind, u, reply)
        results.append({"kind": kind, "ask": q, "qq": u["qq"],
                        "call": u["call"], "nick": u["nick"],
                        "reply": reply[:160], "ok": ok, "why": why,
                        "ms": round((time.time() - t0) * 1000), "err": err})
        flag = "✔" if ok else "✘"
        print(f"[{i:02d}][{kind:4s}] {flag} {q}  ← {reply[:60]!r} ({why})")
        if err:
            print(f"      !! {err}")
        await asyncio.sleep(args.gap)

    out = sandbox / "data/replay_profile_quiz.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n===== 统计 =====")
    for kind in ("call", "qq", "nick"):
        rows = [r for r in results if r["kind"] == kind]
        if not rows:
            continue
        n = sum(1 for r in rows if r["ok"])
        print(f"{kind:4s}: {n}/{len(rows)} 答对 ({n * 100 // len(rows)}%)")
    print(f"报告: {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", default="/tmp/replay_app")
    ap.add_argument("--gid", default="100000016")
    ap.add_argument("--self-id", default="100000010")
    ap.add_argument("--bot-name", default="大肥鱼")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--gap", type=float, default=2.0)
    ap.add_argument("--settle", type=float, default=2.0)
    ap.add_argument("--wait-reply", type=float, default=35.0)
    ap.add_argument("--timeout", type=float, default=150.0)
    a = ap.parse_args()
    return asyncio.run(_main(a))


if __name__ == "__main__":
    sys.exit(main())
