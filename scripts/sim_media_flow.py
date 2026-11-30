#!/usr/bin/env python3
"""媒体搁置链路离线模拟（2026-11-30）。

不连 NapCat、不发真消息、不调真模型：假 Bot + 假事件把
「引用媒体 → ack → 后台 skill → 唤醒 → 引用回答」整条链路跑一遍，
外加工具动态检索的抽样断言。

用法（服务器 one-off 容器，网络断掉）：
    docker run --rm --network none -v /tmp/simroot:/app -w /app <image> \
        python scripts/sim_media_flow.py
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
from pathlib import Path

import nonebot

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

nonebot.init()

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message, MessageSegment

from plugins import chat as C
from services import group_scene, llm, media_skills, media_tasks as mt, segments

GID = "100000016"
UID = "10001"
SELF = 100000010
SK = f"group_{GID}"


class FakeBot:
    self_id = str(SELF)

    def __init__(self, record_file: str = ""):
        self.record_file = record_file
        self.sent: list = []
        self.api_calls: list = []

    async def send(self, ev, msg):
        self.sent.append(msg)
        return {"message_id": 9000 + len(self.sent)}

    async def call_api(self, api, **kw):
        self.api_calls.append((api, kw))
        if api == "get_record":
            return {"file": self.record_file}
        return {}


def make_event(*, mid: str, text: str, quote: dict | None = None,
               reply_mid: str = "") -> GroupMessageEvent:
    segs = []
    rm = reply_mid or str((quote or {}).get("mid") or "")
    if rm:
        segs.append(MessageSegment.reply(int(rm)))
    if text:
        segs.append(MessageSegment.text(text))
    msg = Message(segs)
    ev = GroupMessageEvent(
        time=int(time.time()), self_id=SELF, post_type="message",
        sub_type="normal", user_id=int(UID), message_type="group",
        message_id=int(mid), message=msg, original_message=msg,
        raw_message=text, font=0,
        sender={"user_id": int(UID), "nickname": "模拟甲", "card": ""},
        group_id=int(GID), anonymous=None, to_me=True,
    )
    if quote:
        setattr(ev, "_quoted_media", dict(quote))
    return ev


def has_seg(msg, typ: str) -> bool:
    try:
        return any(getattr(s, "type", "") == typ for s in msg)
    except Exception:
        return False


def seg_text(msg) -> str:
    try:
        return "".join(str(s.data.get("text") or "") for s in msg
                       if getattr(s, "type", "") == "text")
    except Exception:
        return str(msg)


async def main() -> int:
    # 唤醒轮不跑真 worker（会调模型/写记忆）：截下队列项就够验证链路了。
    q = C.session_queues.setdefault(SK, asyncio.Queue())
    grabbed: list = []

    async def fake_worker(bot, sk):
        item = await asyncio.wait_for(q.get(), timeout=5)
        grabbed.append(item)

    C._session_worker = fake_worker

    bot = FakeBot()

    # ---------- ① 引用图片提问 → ack → finish → 唤醒 ----------
    ev1 = make_event(mid="5001", text="这图里是啥",
                     quote={"kind": "image", "mid": "4800",
                            "url": "http://example.invalid/a.jpg",
                            "file": "a.jpg", "file_id": "a.jpg"})
    ok = await C._media_defer_ingress(bot, ev1, "这图里是啥")
    assert ok, "引用图片应当被搁置"
    ack = bot.sent[-1]
    assert has_seg(ack, "reply") and "正在看" in seg_text(ack), seg_text(ack)
    t1 = mt.find_active(SK, "4800")
    assert t1 and t1["state"] == "running", t1
    mt.start(t1["id"])
    mt.finish(t1["id"], "图里是一只橘猫趴在扶梯上")
    await asyncio.sleep(0.3)
    assert grabbed, "finish 之后应当唤醒一轮"
    wev, wtext, _wctx = grabbed.pop()
    assert getattr(wev, "_media_wake", None), "唤醒项要带 _media_wake 标记"
    assert "<reply:4800>" in wtext and "橘猫" in wtext, wtext
    mt.answer(t1["id"])

    # ---------- ② 已处理过的媒体被再问 → 直接唤醒，不再重复 ack ----------
    n_before = len(bot.sent)
    ev2 = make_event(mid="5002", text="再说下这图",
                     quote={"kind": "image", "mid": "4800"})
    ok = await C._media_defer_ingress(bot, ev2, "再说下这图")
    assert ok and len(bot.sent) == n_before, "已处理的媒体再问不应重发 ack"
    await asyncio.sleep(0.3)
    assert grabbed, "再问应当再次唤醒"
    grabbed.pop()

    # ---------- ③ 引用语音 + 「复读一遍」→ RVC（打桩）→ 引用发送 ----------
    tmp = Path(tempfile.mkdtemp(prefix="sim_rec_"))
    src_mp3 = tmp / "in.mp3"
    src_mp3.write_bytes(b"ID3" + b"\0" * 4096)
    out_mp3 = tmp / "out.mp3"
    out_mp3.write_bytes(b"ID3" + b"\0" * 4096)

    import plugins.song_cover as sc
    import services.skill_switch as ss

    async def fake_rvc(path, *, wait_sec=0):
        return out_mp3, ""

    _orig_rvc = sc.rvc_convert_file
    _orig_sw = ss.is_enabled
    sc.rvc_convert_file = fake_rvc
    ss.is_enabled = lambda name: True
    try:
        bot_v = FakeBot(record_file=str(src_mp3))
        ev3 = make_event(mid="5003", text="能不能用你的声音复读一遍",
                         quote={"kind": "voice", "mid": "4900",
                                "url": "", "file": "voicemid.amr"})
        ok = await C._media_defer_ingress(bot_v, ev3, "能不能用你的声音复读一遍")
        assert ok, "引用语音 + 复读 应当被搁置"
        assert "复读了" in seg_text(bot_v.sent[-1]), seg_text(bot_v.sent[-1])
        t3 = mt.find_active(SK, "4900")
        assert t3 and t3["kind"] == "repeat", t3
        await asyncio.sleep(0.8)          # 后台 skill 跑完（假 RVC 很快）
        rec = [m for m in bot_v.sent if has_seg(m, "record")]
        assert rec, "复读成品应当作为语音发出"
        assert has_seg(rec[-1], "reply"), "语音要引用原语音"
        t3 = mt.get(t3["id"])
        assert t3.get("sent") and t3["state"] == "done", t3
        w3 = mt.wake_text(t3)
        assert "<reply:4900>" not in w3 and "已经引用那条消息发好了" in w3, w3
        await asyncio.sleep(0.3)
        assert grabbed, "复读完成也要唤醒补一句"
        grabbed.pop()
    finally:
        sc.rvc_convert_file = _orig_rvc
        ss.is_enabled = _orig_sw

    # ---------- ④ 工具动态检索抽样（真实注册的工具） ----------
    names = [s["function"]["name"] for s in llm.tools_for(
        SK, "你还记得我上次跟你说的那件事吗", kind="ask")]
    assert "send" in names and "stay_silent" in names, names
    assert "recall" in names or "remember" in names, names
    print("SIM_TOOLS", names)

    # ---------- ⑤ 独立工具索引：多查询排序（可用性全放开） ----------
    from services import tool_index as ti
    _orig_avail = llm._AVAIL_FN
    llm.set_availability(lambda name: (True, ""))
    try:
        group_reg = set()
        for s in llm.TOOLS_SPEC:
            n = (s.get("function") or {}).get("name")
            if "group" in llm.TOOL_SCOPES.get(n, {"private"}) \
                    and n not in llm.GROUP_TOOL_DENY:
                group_reg.add(n)
        cases = [
            ("来一首周杰伦的歌", "sing"),
            ("这图哪来的", "vision_source"),
            ("你还记得我上次跟你说的那件事吗", "recall"),
            ("帮我记住他叫小张", "remember"),
            ("今天运势怎么样", "set_call"),      # 只期望「不挂」：停用词回归
        ]
        for q, want in cases:
            got = [s["function"]["name"]
                   for s in llm.tools_for(SK, q, kind="ask")]
            print("SIM_PICK", repr(q), "->", got)
            assert "send" in got and "stay_silent" in got, got
            if want == "set_call":
                assert want not in got, (q, got)
            elif want in group_reg:
                assert want in got, (q, got)
        ranked, src = ti.search(
            list(enumerate(llm.TOOLS_SPEC)), "来一首周杰伦的歌", kind="command")
        assert src == "idf", src
        print("SIM_TOOL_SRC", src,
              [(s["function"]["name"], round(sc, 1)) for _, s, sc in ranked[:3]])
    finally:
        llm.set_availability(_orig_avail)

    print("SIM_OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
