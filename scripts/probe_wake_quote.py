#!/usr/bin/env python3
"""媒体唤醒 / 识图回复的引用兜底探针（2026-11-30）。

背景（用户）：「多媒体相关任务处理完唤醒后，回复并没有引用回复；消息刷远了
大家就不明白她回的是什么。」

离线跑真实 `_session_worker`（LLM 打桩、假 Bot、不发真消息），断言：
  A. 识图旧链路：图被后面的文字挤出段尾，回复仍引用那张图；
  B. 媒体任务唤醒：段是空的，回复引用任务那条 mid（长文也不走合并转发，
     否则引用只剩卡片里的「回复 @名字」）；
  C. 语音复读已自己引用过原消息（sent=True）→ 唤醒补话不再挂第二个引用。

用法（容器内，网络可断）：
    docker run --rm --network none -v /tmp/probe_root:/app -w /app <image> \
        python scripts/probe_wake_quote.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

import nonebot

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("POWER_MODE", "eco")   # 关掉审核/主动开口，只测发送
os.environ.setdefault("MEDIA_DEFER", "off")
# 先切到临时目录再加载插件：data/ 全部落沙箱，不碰仓库
_SANDBOX = Path(tempfile.mkdtemp(prefix="probe_wake_quote_"))
os.chdir(_SANDBOX)
(_SANDBOX / "data").mkdir(exist_ok=True)
nonebot.init()

from nonebot.adapters.onebot.v11 import (  # noqa: E402
    GroupMessageEvent, Message, MessageSegment)

from plugins import chat as C  # noqa: E402
from services import segments  # noqa: E402

GID = "100000001"
UID = "10001"
SELF = 100000010
SK = f"group_{GID}"

REPLY = {"text": "", "calls": 0}
FORWARDS: list = []


class FakeBot:
    self_id = str(SELF)

    def __init__(self):
        self.sent: list = []

    async def send(self, ev, msg):
        self.sent.append(msg)
        return {"message_id": 9000 + len(self.sent)}

    async def call_api(self, api, **kw):
        if "forward" in api:
            FORWARDS.append(api)
        return {"message_id": 9000 + len(FORWARDS)}


async def _fake_call_llm(*args, **kwargs):
    REPLY["calls"] += 1
    return REPLY["text"], False


def make_event(mid: str, text: str = "", *, image: bool = False):
    segs = []
    if image:
        segs.append(MessageSegment.image("http://example.invalid/a.jpg"))
    if text:
        segs.append(MessageSegment.text(text))
    msg = Message(segs)
    return GroupMessageEvent(
        time=int(time.time()), self_id=SELF, post_type="message",
        sub_type="normal", user_id=int(UID), message_type="group",
        message_id=int(mid), message=msg, original_message=msg,
        raw_message=text, font=0,
        sender={"user_id": int(UID), "nickname": "模拟甲", "card": ""},
        group_id=int(GID), anonymous=None, to_me=True,
    )


def has_reply_to(msg, mid: str) -> bool:
    try:
        return any(getattr(s, "type", "") == "reply"
                   and str((s.data or {}).get("id") or "") == str(mid)
                   for s in msg)
    except Exception:
        return False


def seg_text(msg) -> str:
    try:
        return "".join(str(s.data.get("text") or "") for s in msg
                       if getattr(s, "type", "") == "text")
    except Exception:
        return str(msg)


async def wait_sends(bot: FakeBot, mark: int, timeout: float = 25.0) -> list:
    waited = 0.0
    while not bot.sent[mark:] and waited < timeout:
        await asyncio.sleep(0.25)
        waited += 0.25
    return bot.sent[mark:]


async def main() -> int:
    C.call_llm = _fake_call_llm
    bot = FakeBot()

    # ---------- A. 识图旧链路：图被后面的文字挤出段尾 ----------
    REPLY["text"] = ("图里是一只橘猫趴在扶梯上，懒洋洋地晒着太阳，"
                     "尾巴还一甩一甩的，看着就很舒服。")      # > 20 字
    ev_img = make_event("4800", "", image=True)
    later = make_event("4801", "对了，等下吃啥")
    segments.push(SK, later, "对了，等下吃啥", name="模拟乙", uid="10002",
                  mid="4801", gid=GID)
    segments._URGENT[SK] = True
    setattr(ev_img, "_vision_mid", "4800")
    mark = len(bot.sent)
    C.session_queues[SK].put_nowait(
        (ev_img, "[图片识别结果] 一只橘猫趴在扶梯上", []))
    C.session_workers[SK] = asyncio.create_task(C._session_worker(bot, SK))
    sends = await wait_sends(bot, mark)
    assert sends, "识图回复没发出去"
    assert has_reply_to(sends[0], "4800"), f"识图回复没引用原图: {seg_text(sends[0])}"
    assert not FORWARDS, f"识图长回复不该走合并转发: {FORWARDS}"
    print("A_OK 识图回复引用 4800（长文直发）")

    # ---------- B. 媒体任务唤醒：段为空，直接引任务 mid ----------
    REPLY["text"] = ("视频里他们在山顶放烟花，最后镜头切到一整片云海，"
                     "风把她的头发吹得乱七八糟。")
    ev_w = make_event("6001", "")
    wake = {"id": "t1", "kind": "video", "mid": "4900", "name": "模拟甲",
            "sent": False, "detail": "山顶烟花 + 云海", "brief": ""}
    setattr(ev_w, "_media_wake", dict(wake))
    mark = len(bot.sent)
    C.session_queues[SK].put_nowait(
        (ev_w, "【后台任务结果 · 视频消息 #4900】\n山顶烟花 + 云海", []))
    sends = await wait_sends(bot, mark)
    assert sends, "唤醒回复没发出去"
    assert has_reply_to(sends[0], "4900"), f"唤醒回复没引用任务消息: {seg_text(sends[0])}"
    assert not FORWARDS, f"唤醒长回复不该走合并转发: {FORWARDS}"
    print("B_OK 唤醒回复引用 4900（长文直发）")

    # ---------- C. 语音复读已引用过 → 补话不再引 ----------
    REPLY["text"] = "好嘞，再来一遍～"
    ev_r = make_event("6002", "")
    setattr(ev_r, "_media_wake", {"id": "t2", "kind": "repeat", "mid": "4900",
                                  "name": "模拟甲", "sent": True})
    mark = len(bot.sent)
    C.session_queues[SK].put_nowait(
        (ev_r, "【后台任务结果 · 语音消息 #4900】已复读", []))
    sends = await wait_sends(bot, mark)
    assert sends, "复读补话没发出去"
    assert not has_reply_to(sends[0], "4900"), "复读补话不应再引用同一条"
    print("C_OK 复读补话不重复引用")

    print("PROBE_OK", REPLY["calls"], "llm calls")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
