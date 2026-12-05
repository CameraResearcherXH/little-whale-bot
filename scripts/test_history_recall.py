#!/usr/bin/env python3
# scripts/test_history_recall.py
"""模拟「有人问 15 条之前说过什么」——她记不记得 / 会不会自己翻 / 概要在不在。

用户 2026-12-05：
  「你测下如果有人问到 15 条前的消息内容，那么是否能记得，是否能在这轮顺便
    伸手翻下 20 条文，或者是我们更早消息概要能让他看到。而不是回复折叠了看不到。
    可以用实际消息模拟测试。」

为什么值得单独测
----------------
群聊这一轮她看到的是两段东西：
  · 当前段（`segments.format`）—— 最多 20 条，但通常只有 1~5 条；
  · 历史块（`group_scene.history_lines(gid, MOOD_JUDGE_CTX=8)`）—— 只有 **8 条**。
15 条之前的事，两段都盖不到；能救的只有两条路：
  ① 模型自己写 `[[HISTORY|20]]` 往上翻（`services.llm._history_slice`）；
  ② 前文概要在 prompt 里（`conv_state` 折叠块）。
这个脚本就是把这两条路摆出来看：事实在不在 prompt 里、翻得到翻不到、
真模型会不会主动翻。

用法（在容器里跑，不碰线上群）：
    docker exec -it qq-grok-bot python scripts/test_history_recall.py
    docker exec -it qq-grok-bot python scripts/test_history_recall.py --no-llm   # 不花钱
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

GID = "900000123"          # 假群，别用线上群号
BOT_QQ = "900000999"       # 假 bot
FACT = "布丁"               # 埋在 15 条之前的事实
QUESTION = "我刚才说我猫叫什么来着？"

# 25 条真实口吻的群聊；事实放在倒数第 15 条
CHAT = [
    ("小堂主", "20001", "今天中午吃啥"),
    ("阿明", "10001", "食堂三楼那个窗口又涨价了"),
    ("晓霜", "20002", "涨到多少了"),
    ("阿明", "10001", "14 块"),
    ("小堂主", "20001", "离谱"),
    ("晓霜", "20002", "我昨天买了个新键盘"),
    ("阿明", "10001", "什么轴的"),
    ("晓霜", "20002", "茶轴，声音有点大"),
    ("小堂主", "20001", "室友不打死你"),
    ("晓霜", "20002", "他打游戏比我还响"),
    # ↓ 倒数第 15 条：这就是「15 条之前」的事实
    ("阿明", "10001", f"我家猫叫{FACT}，三岁了"),
    ("小堂主", "20001", "布偶还是橘猫"),
    ("阿明", "10001", "橘的"),
    ("晓霜", "20002", "橘猫都胖"),
    ("阿明", "10001", "它不胖，就是毛厚"),
    ("小堂主", "20001", "嘴硬"),
    ("晓霜", "20002", "晚上开黑吗"),
    ("小堂主", "20001", "几点"),
    ("晓霜", "20002", "九点吧"),
    ("阿明", "10001", "我九点半"),
    ("小堂主", "20001", "那就九点半"),
    ("晓霜", "20002", "行"),
    ("阿明", "10001", "先吃饭去了"),
    ("小堂主", "20001", "去吧"),
]


def _mk_event():
    return types.SimpleNamespace(
        group_id=int(GID), message_id=990001, user_id=10001,
        self_id=int(BOT_QQ), is_tome=lambda: True,
        get_plaintext=lambda: QUESTION, get_message=lambda: [],
    )


def seed_scene(gs) -> None:
    """按真实链路灌进群聊现场（内存），不写线上对话日志。"""
    base = time.time() - len(CHAT) * 20
    for i, (name, qq, text) in enumerate(CHAT):
        gs.observe(GID, mid=str(910000 + i), qq=qq, name=name, text=text,
                   is_bot=False, bot_qq=BOT_QQ, no_audit=True,
                   ts=base + i * 20)
    # 最后一条：⭐ 问她（在叫她）
    gs.observe(GID, mid="919999", qq="10001", name="阿明", text=QUESTION,
               to_qq=BOT_QQ, to_reason="at", is_bot=False, bot_qq=BOT_QQ,
               no_audit=True, ts=time.time())


def seg_text(segments_mod) -> str:
    rec = [{
        "name": "阿明", "uid": "10001", "mid": "919999", "text": QUESTION,
        "ts": time.time(), "to_kind": "bot", "to_qq": BOT_QQ, "to_conf": 0.99,
    }]
    return segments_mod.format(rec)


def _fake_httpx(captured: dict, reply: str):
    class _Resp:
        def __init__(self, data):
            self._d = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._d

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None, **kw):  # noqa: A002
            captured["last"] = json or {}
            return _Resp({"choices": [{"message": {"content": reply}}],
                          "usage": {}})

        async def get(self, url, **kw):
            return _Resp({})

    return types.SimpleNamespace(AsyncClient=_Client,
                                 TimeoutException=Exception)


def payload_all(captured: dict) -> str:
    msgs = (captured.get("last") or {}).get("messages") or []
    return "\n".join(str(m.get("content") or "") for m in msgs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="只查上下文/翻历史，不调真模型")
    args = ap.parse_args()

    import nonebot
    try:
        nonebot.init()
    except Exception:
        pass

    from services import group_scene, segments
    from services import llm as L

    print("=" * 68)
    print(f"  假群 {GID}｜{len(CHAT)} 条铺垫｜事实「{FACT}」在倒数第 15 条")
    print("=" * 68)

    seed_scene(group_scene)

    text = seg_text(segments)
    ctx = group_scene.history_lines(GID, 8)
    print(f"\n[1] 这一轮她手里的东西：当前段 {len(text)} 字｜历史块 {len(ctx)} 条")
    print("    历史块里有没有事实：", any(FACT in x for x in ctx))
    print("    当前段里有没有事实：", FACT in text)

    # ---------- 2. 真代码拼 prompt，假客户端抓请求 ----------
    L.set_tool_context(bot=None, event=_mk_event(), speaker_qq="10001",
                       speaker_name="阿明", addressed=True, newer_count=0)
    cap = {}
    real_httpx = L.httpx
    L.httpx = _fake_httpx(cap, "（假回复，只为抓 payload）")
    try:
        asyncio.get_event_loop().run_until_complete(
            L.call_llm(f"group_{GID}", text, group_context=ctx,
                       speaker_qq="10001", speaker_name="阿明"))
    finally:
        L.httpx = real_httpx
    blob = payload_all(cap)
    print(f"\n[2] 实际发给模型的 prompt：{len(blob)} 字｜含事实：{FACT in blob}")
    # 事实在不在「历史群聊」块里
    _hist_idx = blob.find("历史群聊")
    if _hist_idx >= 0:
        _hist = blob[_hist_idx:_hist_idx + 3000]
        print(f"    「历史群聊」块 {len(_hist)} 字｜含事实：{FACT in _hist}")

    # ---------- 3. 她自己翻 20 条 ----------
    print("\n[3] 直接调 _history_slice('20')（= 她写 [[HISTORY|20]] 时走的那条路）")
    try:
        got = asyncio.get_event_loop().run_until_complete(L._history_slice("20"))
    except Exception as e:
        got = f"(调用失败: {type(e).__name__}: {e})"
    print(f"    翻到 {len(str(got))} 字｜含事实：{FACT in str(got)}")
    print("    片段：", str(got).replace("\n", " / ")[:220])

    if args.no_llm:
        print("\n（--no-llm：跳过真模型）")
        return 0

    # ---------- 4. 真模型：她会不会主动翻 ----------
    print("\n[4] 真模型跑一次（看她会不会主动 [[HISTORY|20]]）")
    t0 = time.time()
    try:
        reply, _ = asyncio.get_event_loop().run_until_complete(
            L.call_llm(f"group_{GID}", text, group_context=ctx,
                       speaker_qq="10001", speaker_name="阿明"))
    except Exception as e:
        reply = f"(调用失败: {type(e).__name__}: {e})"
    print(f"    耗时 {time.time() - t0:.1f}s")
    print(f"    回复：{str(reply).replace(chr(10), ' ')[:200]}")
    print(f"    答对（提到「{FACT}」）：{FACT in str(reply)}")
    print(f"    有没有说看不到/折叠："
          f"{any(k in str(reply) for k in ('看不到', '没看到', '翻不到', '折叠', '不记得'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
