#!/usr/bin/env python3
# scripts/test_voice_repeat.py
"""「让她复读音频」的入口测试（2026-12-05）。

用户：「可以看下我让她复读音频不行」。

先查了日志：6 小时内一条 `[MEDIA]` 都没有 → 说明**入口根本没触发**，
不是 RVC 失败（rvc 技能开关是 True）。代码里找到三个洞：
  ① 私聊完全不接（`_media_defer_ingress` 只认 GroupMessageEvent）；
  ② 发一条语音 + 文字「复读这个」→ `_event_media_kind` 不认 record，直接 return False；
  ③ 纯文字「把刚才那条语音复读一下」→ 没有引用就拿不到是哪条。
这个脚本把四种说法都摆出来，验入口判定（不发真语音、不花算力）。

用法：
    docker exec -it qq-grok-bot python scripts/test_voice_repeat.py
"""
from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_fails: list = []


def ok(msg: str) -> None:
    print(f"  ✅ {msg}")


def bad(msg: str) -> None:
    _fails.append(msg)
    print(f"  ❌ {msg}")


def _mk_group(chat, mid: int, msg_cq: str, uid: int = 10001,
              gid: int = 900000123):
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message
    from nonebot.adapters.onebot.v11.event import Sender
    m = Message(msg_cq)
    return GroupMessageEvent(
        time=1, self_id=900000999, post_type="message", sub_type="normal",
        user_id=uid, message_type="group", message_id=mid,
        message=m, original_message=m, raw_message=str(m), font=0,
        sender=Sender(user_id=uid), to_me=True, group_id=gid,
    )


def _mk_private(chat, mid: int, msg_cq: str, uid: int = 10001):
    from nonebot.adapters.onebot.v11 import PrivateMessageEvent, Message
    from nonebot.adapters.onebot.v11.event import Sender
    m = Message(msg_cq)
    return PrivateMessageEvent(
        time=1, self_id=900000999, post_type="message", sub_type="friend",
        user_id=uid, message_type="private", message_id=mid,
        message=m, original_message=m, raw_message=str(m), font=0,
        sender=Sender(user_id=uid), to_me=True,
    )


async def main() -> int:
    import nonebot
    try:
        nonebot.init()
    except Exception:
        pass

    import plugins.chat as chat

    print("=" * 68)
    print("  「复读音频」入口判定")
    print("=" * 68)

    # 打桩：别真的去 ack / 跑 RVC
    calls: list = []

    async def _fake_ack(*a, **k):
        calls.append(("ack", a[2] if len(a) > 2 else ""))
        return True

    async def _fake_run_task(task, src, bot):
        calls.append(("task", task.get("kind"), src.get("mid")))

    chat.media_ack = _fake_ack
    from services import media_skills
    media_skills.run_task = _fake_run_task

    VOICE_CQ = "[CQ:record,file=abc.amr,url=https://x/y.amr]"

    # ---------- ① 群聊：引用语音 + 复读 ----------
    print("\n[1] 群聊：引用语音 + 「复读一下」")
    ev = _mk_group(chat, 1001, "复读一下", gid=900000123)
    ev._quoted_media = {"kind": "voice", "mid": "555", "file": "abc.amr",
                        "url": "", "qq": "10001"}
    calls.clear()
    got = await chat._media_defer_ingress(None, ev, "复读一下")
    await asyncio.sleep(0.05)     # run_task 是 create_task 起的
    ok("接住了") if got else bad("没接住（引用语音 + 复读）")
    ok(f"建了 repeat 任务：{calls}") if any(
        c[0] == "task" and c[1] == "repeat" for c in calls) else bad(f"任务不对：{calls}")

    # ---------- ② 私聊：引用语音 + 复读 ----------
    print("\n[2] 私聊：引用语音 + 「复读一下」（改前这里直接 False）")
    ev = _mk_private(chat, 1002, "复读一下")
    ev._quoted_media = {"kind": "voice", "mid": "556", "file": "abc.amr",
                        "url": "", "qq": "10001"}
    calls.clear()
    got = await chat._media_defer_ingress(None, ev, "复读一下")
    await asyncio.sleep(0.05)
    ok("接住了") if got else bad("没接住（私聊引用语音）")

    # ---------- ③ 群聊：发语音 + 文字「复读这个」 ----------
    print("\n[3] 群聊：这条本身就是语音 + 「复读这个」")
    ev = _mk_group(chat, 1003, VOICE_CQ, gid=900000124)
    calls.clear()
    got = await chat._media_defer_ingress(None, ev, "复读这个")
    await asyncio.sleep(0.05)
    ok("接住了") if got else bad("没接住（语音本身 + 复读）")

    # ---------- ④ 群聊：纯文字「把刚才那条语音复读一下」 ----------
    print("\n[4] 群聊：先发语音，再纯文字「把刚才那条语音复读一下」")
    ev_voice = _mk_group(chat, 1004, VOICE_CQ, gid=900000125)
    chat._remember_voice("group_900000125", ev_voice)
    ev = _mk_group(chat, 1005, "把刚才那条语音复读一下", gid=900000125)
    calls.clear()
    got = await chat._media_defer_ingress(None, ev, "把刚才那条语音复读一下")
    await asyncio.sleep(0.05)
    ok("接住了（用最近一条语音）") if got else bad("没接住（纯文字复读）")

    # ---------- ⑤ 不该误伤 ----------
    print("\n[5] 普通聊天不该被当成复读")
    for i, t in enumerate(("今天吃啥", "你俩复读机啊", "哈哈哈哈")):
        ev = _mk_group(chat, 1100 + i, t, gid=900000126)
        got = await chat._media_defer_ingress(None, ev, t)
        ok(f"「{t}」→ 不接") if not got else bad(f"「{t}」被误判成复读")

    # ---------- ⑥ skill 自身的兜底 ----------
    print("\n[6] _voice_repeat 没文件时要有话可说（不能抛异常）")
    try:
        txt, sent = await media_skills._voice_repeat({}, None, {})
        ok(f"返回兜底：{txt}（sent={sent}）") if (not sent and txt) \
            else bad(f"兜底不对：{txt}, {sent}")
    except Exception as e:
        bad(f"_voice_repeat 抛异常：{type(e).__name__}: {e}")

    print("\n" + "=" * 68)
    if _fails:
        print(f"  ❌ {len(_fails)} 项未通过")
        for f in _fails:
            print("    ·", f)
        return 1
    print("  ✅ 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.get_event_loop().run_until_complete(main()))
