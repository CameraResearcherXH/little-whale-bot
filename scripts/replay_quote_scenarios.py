#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""引用语义场景回放（S1–S4）：真实管线 + 真实审核 LLM，看标签和她实际怎么回。

背景（2026-11-30 用户）：
  「别人引用其他人的话 @她/叫她 → 是把话题拉给她聊，不是回被引用的那条；
    她引用了别人的话再被引用、别人附和 → 也不一定是回她；
    引用她的话但说别的事 → 又是另一种。」
  标签链修完后（@ > 喊名 > 引用；quote_me/quote_other 必审；
  分段行带「引用了你的话 / 借了X的话头」），用这四个场景回放验证。

与 replay_closed_loop.py 的区别：
  · 消息是**脚本构造的**（可带 reply 段），不是从对话日志采样；
  · 假 get_msg 返回构造好的被引用消息，完整走 `_reply_quote` → 引用块 →
    收发件人 → 审核 LLM → 分段 → 回复解析；
  · S3/S4 不叫她，预期她沉默 —— 此时显式调一次审核，验标签有没有被纠正。

用法（容器内，先建沙箱 /tmp/replay_app，data 为线上副本）：
  docker exec -w /tmp/replay_app qq-grok-bot \
      python /app/scripts/replay_quote_scenarios.py --gid 100000016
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

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import replay_closed_loop as R  # noqa: E402

# 假 get_msg：message_id -> 被引用消息（user_id/sender/time/message）
QUOTED: dict = {}


def _quote_entry(qq: str, name: str, text: str, ts: float) -> dict:
    return {
        "message_id": 0,
        "user_id": int(qq),
        "sender": {"user_id": int(qq), "nickname": name, "card": name},
        "time": int(ts),
        "message": [{"type": "text", "data": {"text": text}}],
    }


def make_event(rec: dict, self_id: str, mid: int):
    from nonebot.adapters.onebot.v11 import GroupMessageEvent

    segs = []
    if rec.get("reply"):
        segs.append({"type": "reply", "data": {"id": str(rec["reply"])}})
    ats = [str(q) for q in (rec.get("at") or [])]
    for q in ats:
        segs.append({"type": "at", "data": {"qq": q}})
    text = str(rec.get("text") or "")
    if text or not segs:
        segs.append({"type": "text", "data": {"text": text}})
    return GroupMessageEvent.model_validate({
        "time": int(rec.get("ts") or time.time()),
        "self_id": int(self_id),
        "post_type": "message",
        "sub_type": "normal",
        "user_id": int(rec.get("qq") or 0),
        "message_type": "group",
        "group_id": int(rec.get("gid") or 0),
        "message_id": mid,
        "message": segs,
        "original_message": segs,
        "raw_message": text,
        "font": 0,
        "sender": {"user_id": int(rec.get("qq") or 0),
                   "nickname": str(rec.get("name") or ""), "card": ""},
        "to_me": self_id in ats,
    })


def _scenario_s1(bot_name: str) -> dict:
    """a) 引用别人的话 + @她 → 拉话题给她聊。"""
    return {
        "name": "S1 引用别人+@她",
        "ctx": [
            {"mid": "5001", "qq": "20002", "name": "阿明",
             "text": "这猫好胖啊，躺得比我还会摆烂"},
        ],
        "target": {"mid": "5002", "qq": "30003", "name": "老王",
                   "reply": "5001", "at": [None],  # None -> self_id，运行时替换
                   "text": f"{bot_name} 你看这猫是不是太胖了"},
        "expect": "→ 你（@，引用别人只是话头）",
    }


def _scenario_s2(bot_name: str) -> dict:
    """a') 引用别人的话 + 喊她名字（无 @）。"""
    return {
        "name": "S2 引用别人+喊名(无@)",
        "ctx": [
            {"mid": "5101", "qq": "20002", "name": "阿明",
             "text": "这个月还更新吗，等麻了"},
        ],
        "target": {"mid": "5102", "qq": "30003", "name": "老王",
                   "reply": "5101",
                   "text": f"{bot_name} 据说这周更新，你信吗"},
        "expect": "→ 你（喊名，引用别人只是话头）",
    }


def _scenario_s3(bot_name: str) -> dict:
    """b) 引用她的话 + 附和第三方 → 不是回她。"""
    return {
        "name": "S3 引用她+附和老王",
        "ctx": [
            {"mid": "5201", "qq": "20002", "name": "阿明",
             "text": "这家店真不错"},
            {"mid": "5202", "qq": "30003", "name": "老王",
             "text": "下次还去，我请"},
            {"mid": "5299", "qq": None, "name": "你", "bot": True,
             "text": "我觉得挺好吃的，就是有点咸"},
        ],
        "target": {"mid": "5203", "qq": "20002", "name": "阿明",
                   "reply": "5299",
                   "text": "老王说得对，我同意，下周再去一次"},
        "expect": "不是她（按正文：在附和老王）",
    }


def _scenario_s4(bot_name: str) -> dict:
    """c) 引用她的话 + 聊别的事 → 不是回那句。"""
    return {
        "name": "S4 引用她+说别的事",
        "ctx": [
            {"mid": "5301", "qq": "20002", "name": "阿明",
             "text": "周末去爬山吗"},
            {"mid": "5399", "qq": None, "name": "你", "bot": True,
             "text": "周末可能下雨，记得带伞"},
        ],
        "target": {"mid": "5302", "qq": "30003", "name": "老王",
                   "reply": "5399",
                   "text": "所以明天几点集合？我七点就能到"},
        "expect": "不是她（在问集合时间）",
    }


def _seed(gid: str, self_id: str, sc: dict) -> None:
    from services import group_scene as gs
    from services import segments

    gs.clear(gid)
    key = f"group_{gid}"
    segments._BUF.pop(key, None)
    segments._URGENT.pop(key, None)
    segments._PROCESSED.pop(key, None)

    now = time.time()
    for i, row in enumerate(sc["ctx"]):
        mid = str(row["mid"])
        is_bot = bool(row.get("bot"))
        qq = str(row.get("qq") or (self_id if is_bot else ""))
        ts = now - (len(sc["ctx"]) - i) * 12.0
        QUOTED[mid] = _quote_entry(qq, str(row.get("name") or ""),
                                   str(row.get("text") or ""), ts)
        meta = gs.observe(
            gid, mid=mid, qq=qq, name=str(row.get("name") or ""),
            text=str(row.get("text") or ""), is_bot=is_bot,
            bot_qq=self_id, ts=ts,
        )
        segments.push(
            key, None, str(row.get("text") or ""),
            name=str(row.get("name") or ""), uid=qq, mid=mid,
            ts=ts, gid=gid,
            to_kind=str(meta.get("to_kind") or ""),
            to_name=str(meta.get("to_name") or ""),
            to_qq=str(meta.get("to_qq") or ""),
            to_conf=float(meta.get("to_conf") or 0.0),
        )


def _label(gid: str, mid: str) -> dict:
    from services import group_scene as gs

    m = gs.find_by_mid(gid, mid)
    return {k: m.get(k) for k in
            ("to_kind", "to_name", "to_qq", "to_reason", "to_conf",
             "quote_kind", "quote_name", "quote_text", "hard_reason")}


async def _run_one(args, bot, self_id: str, bot_name: str, sc: dict,
                   mid: int) -> dict:
    from nonebot.message import handle_event
    from services import group_scene as gs
    from services import scene_auditor

    gid = str(args.gid)
    _seed(gid, self_id, sc)
    target = dict(sc["target"])
    target["gid"] = gid
    ats = [self_id if q is None else str(q) for q in (target.get("at") or [])]
    target["at"] = ats
    ts = time.time()
    QUOTED[str(target["mid"])] = _quote_entry(
        str(target["qq"]), str(target.get("name") or ""), "", ts)

    ev = make_event(target, self_id, mid)
    mark = len(R.REC.sends)
    t0 = time.time()
    err = ""
    try:
        await asyncio.wait_for(handle_event(bot, ev), timeout=args.timeout)
    except asyncio.TimeoutError:
        err = "timeout"
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    waited = 0.0
    while not R.REC.sends[mark:] and waited < args.wait_reply:
        await asyncio.sleep(0.5)
        waited += 0.5

    before = _label(gid, str(mid))
    # 她沉默时回复路径不会调审核 → 显式审一次（真实 LLM），验标签能否纠正
    if not R.REC.sends[mark:]:
        try:
            await asyncio.wait_for(
                scene_auditor.audit_recent(
                    gid, bot_qq=self_id, bot_name=bot_name,
                    names=gs.names_of(gid, {}), force=True,
                ),
                timeout=scene_auditor.TIMEOUT + 5,
            )
        except Exception as e:
            err = (err + f" audit:{type(e).__name__}").strip()
    after = _label(gid, str(mid))
    await asyncio.sleep(args.settle)
    sends = R.REC.sends[mark:]
    return {
        "scenario": sc["name"],
        "expect": sc["expect"],
        "err": err,
        "cost_s": round(time.time() - t0, 1),
        "replied": bool(sends),
        "send_text": R._sent_text(sends[0])[:200] if sends else "",
        "label_before_audit": before,
        "label": after,
    }


async def _main(args) -> int:
    sandbox = R._prep_env(args) if hasattr(R, "_prep_env") else None
    if sandbox is None:
        raise SystemExit("replay_closed_loop._prep_env 缺失")
    self_id = str(args.self_id)
    sid_file = sandbox / "data/self_id.json"
    if sid_file.exists():
        try:
            d = json.loads(sid_file.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d = d.get("self_id") or (d.get("accounts") or [""])[0]
            if d:
                self_id = str(d)
        except Exception:
            pass

    import nonebot
    nonebot.init()
    driver = nonebot.get_driver()
    ReplayAdapter, ReplayBot = R._make_bot_classes()

    class QBot(ReplayBot):
        async def call_api(self, api: str, **data):
            if api == "get_msg":
                q = QUOTED.get(str(data.get("message_id")))
                if q:
                    return dict(q)
            return await super().call_api(api, **data)

    driver.register_adapter(ReplayAdapter)
    nonebot.load_plugin("plugins.chat")
    import plugins.chat as chat  # noqa: E402
    from services import group_scene as _gs  # noqa: E402

    # 场景现场是脚本造的，别让 ensure_seeded 从沙箱对话日志再灌真实群聊
    # （否则 clear 后第一批事件就把造好的上下文冲掉，标签也无从验证）。
    _gs.ensure_seeded = lambda gid: None
    _gs._ensure_seeded = _gs.ensure_seeded

    gid = str(args.gid)
    bot_name = chat._bot_name(gid, self_id)
    print(f"沙箱 {sandbox}｜gid {gid}｜self {self_id}｜她叫「{bot_name}」")

    bot = QBot(ReplayAdapter(driver), self_id)
    # `_reply_quote` 走模块级 get_bot()（不是事件里带来的 bot），回放里必须
    # 指向这个假 bot，否则 get_msg 拿不到被引用原文 → 引用语义整条链失效。
    chat.get_bot = lambda: bot
    scen = [_scenario_s1(bot_name), _scenario_s2(bot_name),
            _scenario_s3(bot_name), _scenario_s4(bot_name)]
    results = []
    for i, sc in enumerate(scen, 1):
        print(f"\n=== {sc['name']}｜预期：{sc['expect']}")
        res = await _run_one(args, bot, self_id, bot_name, sc, 990000 + i)
        results.append(res)
        lb = res["label_before_audit"]
        la = res["label"]
        print(f"  硬逻辑: {lb['to_kind']}/{lb['to_name']!r} "
              f"reason={lb['to_reason']} conf={lb['to_conf']} "
              f"quote={lb['quote_kind']}")
        if la != lb:
            print(f"  审核后: {la['to_kind']}/{la['to_name']!r} "
                  f"reason={la['to_reason']} conf={la['to_conf']}")
        print(f"  回复: {'有' if res['replied'] else '沉默'} "
              f"({res['cost_s']}s) {res['send_text']!r}")
        if res["err"]:
            print(f"  !! {res['err']}")
        await asyncio.sleep(args.gap)

    out = sandbox / "data/replay_quote_scenarios.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"\n报告: {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", default="/tmp/replay_app")
    ap.add_argument("--gid", default="100000016")
    ap.add_argument("--self-id", default="100000010")
    ap.add_argument("--gap", type=float, default=15.0)
    ap.add_argument("--settle", type=float, default=3.0)
    ap.add_argument("--wait-reply", type=float, default=60.0)
    ap.add_argument("--timeout", type=float, default=150.0)
    a = ap.parse_args()
    return asyncio.run(_main(a))


if __name__ == "__main__":
    sys.exit(main())
