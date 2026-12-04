#!/usr/bin/env python3
# scripts/simulate_agent_flow.py
"""Agent Flow v4 本地联调：不连 QQ / 不调云端，验证各组件协作。

覆盖：
  · ReplySession：final / tool / WAITING_USER / resume / max rounds
  · 风格 / 梗标记解析
  · ContextSlice 去重
  · ToolRegistry 扫描 / 检索
  · CustomHTTPAdapter 入站
  · NoneBotBridge 入站
  · DecisionStore 匹配 / 过期
  · 硬件推荐
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.context.meme import parse_meme_choice  # noqa: E402
from services.context.style import parse_style_choice  # noqa: E402
from services.contracts import (  # noqa: E402
    ContextSlice, DecisionRequest, DecisionResponse, ToolResult,
)
from services.decisions import DecisionStore  # noqa: E402
from services.reply_session import ReplySession  # noqa: E402
from services.tooling import ToolRegistry  # noqa: E402

ROWS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    ROWS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if detail else ""))


async def _no_tool(name, args, ctx):
    return ToolResult(status="ok", summary="done")


async def scenario_final():
    s = ReplySession(session_id="group_1", current_text="在吗")
    s.start()

    async def main(msgs, tools):
        return {"content": "在呢"}

    out = await s.run(main, _no_tool)
    check("final 直出", out["status"] == "final" and out["text"] == "在呢", out.get("status", ""))
    check("final close", s.state == "CLOSED" and s.outcome is not None, s.state)


async def scenario_tool_and_markers():
    s = ReplySession(session_id="group_1", current_text="帮我抽塔罗")
    s.start()
    calls = {"n": 0}

    async def main(msgs, tools):
        if not any(m.get("role") == "tool" for m in msgs):
            return {"tool_calls": [{"id": "c1", "function": {
                "name": "tarot_draw", "arguments": '{"qq":"42"}'}}]}
        return {"content": "好呀 [[STYLE|S2]] [[MEME|补天|use]]"}

    async def tool(name, args, ctx):
        calls["n"] += 1
        return ToolResult(status="ok", summary="逆位愚者", artifact_id="a1")

    out = await s.run(main, tool)
    check("tool 调用", calls["n"] == 1, str(calls["n"]))
    check("tool 回填", any(m.get("role") == "tool" for m in s.messages))
    check("风格标记剥掉", out["text"] == "好呀" and s.style_used == "S2", out["text"])
    check("梗标记剥掉", s.meme_used == "补天", s.meme_used)
    check("artifact 保留", "a1" in s.artifacts, str(list(s.artifacts)))


async def scenario_waiting_user():
    s = ReplySession(session_id="group_1", current_text="发吗")
    s.start()

    async def main(msgs, tools):
        if not any(m.get("role") == "tool" for m in msgs):
            return {"tool_calls": [{"id": "ask1", "function": {
                "name": "ask_user",
                "arguments": '{"question":"发吗","options":[{"id":"yes","label":"允许"},{"id":"no","label":"拒绝"}]}'}}]}
        return {"content": "好，发了"}

    out = await s.run(main, _no_tool)
    check("WAITING_USER", out["status"] == "waiting_user" and s.state == "WAITING_USER",
          out.get("status", ""))
    req = s.pending_decision
    check("decision 选项", req is not None and len(req.options) == 2,
          str(len(req.options) if req else 0))
    if req:
        s.resume_decision(DecisionResponse(
            decision_id=req.decision_id, session_id=req.session_id,
            selected="yes", user_id="42"))
    out2 = await s.run(main, _no_tool)
    check("resume 后 final", out2["status"] == "final" and s.state == "CLOSED", out2.get("status", ""))
    check("ask_user 回填", any(m.get("name") == "ask_user" for m in s.messages))


async def scenario_max_rounds():
    s = ReplySession(session_id="group_1", current_text="循环", max_tool_rounds=2)
    s.start()

    async def main(msgs, tools):
        return {"tool_calls": [{"id": "c", "function": {
            "name": "echo", "arguments": "{}"}}]}

    out = await s.run(main, _no_tool)
    check("轮数上限收尾", out["status"] == "final" and s.state == "CLOSED", out.get("status", ""))


def scenario_context_dedupe():
    s = ReplySession(session_id="group_1")
    s.add_context(ContextSlice(key="style", text="old", priority=10))
    s.add_context(ContextSlice(key="style", text="new", priority=20))
    check("ContextSlice 去重", s.context["style"].text == "new", s.context["style"].text)


def scenario_tool_registry():
    from services.tooling.manifest import to_openai_spec

    r = ToolRegistry()
    stats = r.load_dir("plugins/third")
    check("manifest 扫描", stats.get("tools", 0) >= 3, str(stats))
    hits = [m.name for m in r.search("帮我抽张塔罗")]
    check("tarot 检索", "tarot_draw" in hits, ",".join(hits))
    specs = [(i, to_openai_spec(m)) for i, m in enumerate(r.all())]
    ranked, src = r.rank_specs(specs, "帮我抽张塔罗", kind="command")
    names = [spec["function"]["name"] for _, spec, _ in ranked[:3]]
    check("registry 排序入口", "tarot_draw" in names, f"{src}:{','.join(names)}")


def scenario_adapters():
    from services.adapters.custom_http import CustomHTTPAdapter
    e = CustomHTTPAdapter.from_payload({
        "platform": "discord", "chat_type": "group", "native_id": "1",
        "message_id": "m1", "sender": {"id": "u1", "name": "A"}, "text": "hi",
    })
    check("CustomHTTP 入站", e.session_id == "discord:group:1" and e.text == "hi", e.session_id)

    from services.adapters.nonebot_bridge import NoneBotBridge

    class Sender:
        card = "群名片"
        nickname = "昵称"

    class Msg:
        def __iter__(self):
            return iter([])

    class Ev:
        group_id = 1
        user_id = 2
        message_id = "m2"
        time = 0
        sender = Sender()

        def get_message(self):
            return Msg()

        def get_plaintext(self):
            return "hi"

    e2 = NoneBotBridge.event_to_contract(Ev())
    check("NoneBotBridge 入站", e2.session_id == "group_1" and e2.adapter == "nonebot",
          e2.session_id)


async def scenario_ask_user_manager():
    from services.ask_user import AskUserManager

    class Sent:
        message_id = "m_ask"

    class Bot:
        async def send(self, event, message):
            self.sent = str(message)
            return Sent()

    class Ev:
        group_id = 1
        user_id = 42
        message_id = "m_ask"
        reply = None

        def __init__(self, mid="m_ask", text="1"):
            self.message_id = mid
            self._text = text

        def get_plaintext(self):
            return self._text

    with tempfile.TemporaryDirectory() as d:
        st = DecisionStore(Path(d) / "d.json")
        mgr = AskUserManager(store=st)
        bot = Bot()
        ev = Ev()
        task = asyncio.create_task(mgr.ask(
            question="发吗", options=[
                {"id": "yes", "label": "允许"},
                {"id": "no", "label": "拒绝"},
            ], timeout_sec=3, bot=bot, event=ev))
        await asyncio.sleep(0)
        reply = Ev(mid="m_reply", text="1")
        ok = await mgr.handle_event(bot, reply)
        result = await task
        check("ask_user 发问题", "发吗" in bot.sent and "允许" in bot.sent, bot.sent[:40])
        check("ask_user 命中回复", ok and mgr.is_consumed(reply), str(ok))
        check("ask_user 恢复同一轮", "yes" in result, result[:40])


def scenario_decisions():
    with tempfile.TemporaryDirectory() as d:
        st = DecisionStore(Path(d) / "d.json")
        st.put(DecisionRequest(
            decision_id="d1", session_id="group_1", reply_session_id="r1",
            question="?", target_user_id="42", timeout_sec=1))
        check("decision 匹配", st.match("group_1", "42") is not None)
        check("decision 不串人", st.match("group_1", "99") is None)
        time.sleep(1.2)
        check("decision 过期", st.get("d1") is None)


def scenario_hardware():
    from services import hardware
    p = hardware.detect(ROOT)
    rec = hardware.recommend(p)
    check("硬件推荐", bool(rec.get("tier")), f"{rec.get('tier')} / {rec.get('model')}")


async def scenario_portable():
    from services.adapters.custom_http import CustomHTTPAdapter
    from services.contracts import ChatEvent
    from services.portable import PortableBot

    class Adapter:
        def __init__(self):
            self.sent = []

        async def send(self, message):
            self.sent.append(message)
            return "m_sent"

    adapter = Adapter()
    calls = {"n": 0}

    async def main_call(msgs, tools):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"tool_calls": [{"id": "a1", "function": {
                "name": "ask_user",
                "arguments": '{"question":"发吗","options":[{"id":"yes","label":"允许"}]}',
            }}]}
        return {"content": "好，发了 [[STYLE|S1]]"}

    bot = PortableBot(adapter=adapter, main_call=main_call)
    ev = ChatEvent(
        platform="custom", adapter="custom_http", event_id="e1",
        session_id="custom:group:1", chat_type="group", message_id="m1",
        sender_id="u1", sender_name="A", text="在吗")
    out1 = await bot.handle_event(ev)
    check("portable WAITING_USER", out1.get("status") == "waiting_user",
          out1.get("status", ""))
    did = (out1.get("decision") or {}).get("decision_id", "")
    ev2 = ChatEvent(
        platform="custom", adapter="custom_http", event_id="e2",
        session_id="custom:group:1", chat_type="group", message_id="m2",
        sender_id="u1", sender_name="A", text="1")
    out2 = await bot.handle_event(ev2, decision_id=did)
    check("portable resume final",
          out2.get("status") == "final" and out2.get("text") == "好，发了",
          out2.get("text", ""))
    check("portable 出站", len(adapter.sent) >= 2, str(len(adapter.sent)))


async def scenario_custom_http_ask():
    from unittest.mock import patch

    from services.adapters.custom_http import CustomHTTPAdapter
    from services.contracts import DecisionOption, DecisionRequest

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"selected": "yes", "text": "允许", "user_id": "u1"}

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def post(self, *a, **kw):
            return Resp()

    adapter = CustomHTTPAdapter(webhook="http://example.invalid/hook")
    req = DecisionRequest(
        decision_id="d1", session_id="custom:group:1", reply_session_id="r1",
        question="发吗", options=[DecisionOption(id="yes", label="允许")])
    with patch("httpx.AsyncClient", Client):
        resp = await adapter.ask(req)
    check("CustomHTTP ask", resp.selected == "yes" and resp.text == "允许",
          f"{resp.selected}/{resp.text}")


def scenario_retrieval_router():
    from services import retrieval_router
    bundle = {
        "query": "上次说的那件事",
        "layers": [{"source": "memory", "status": "ok", "n": 1},
                   {"source": "archive", "status": "off", "n": 0}],
        "hits": [
            {"source": "memory", "summary": "她说周五要去看海",
             "ago": "11-20", "who": "林穗岁"},
            {"source": "library", "summary": "旧书里提到海边"},
            {"source": "web", "summary": "今天海边有雨"},
        ],
        "confidence": 0.75,
    }
    text = retrieval_router.render(bundle)
    check("RetrievalRouter 渲染",
          "近期" in text and "看海" in text, text[:40])
    check("RetrievalRouter 多源",
          "图书馆" in text and "网页" in text, text[:80])
    check("RetrievalRouter 描述",
          "memory=ok:1" in retrieval_router.describe(bundle),
          retrieval_router.describe(bundle)[:60])


def scenario_markers():
    t, s = parse_style_choice("好 [[STYLE|S2]]")
    check("STYLE 解析", t == "好" and s == "S2", f"{t}/{s}")
    t2, m = parse_meme_choice("笑 [[MEME|补天|use]]")
    check("MEME 解析", t2 == "笑" and m.get("action") == "use", str(m))


async def main() -> int:
    print("=" * 72)
    print("  Agent Flow v4 本地联调")
    print("=" * 72)
    await scenario_final()
    await scenario_tool_and_markers()
    await scenario_waiting_user()
    await scenario_ask_user_manager()
    await scenario_max_rounds()
    scenario_context_dedupe()
    scenario_tool_registry()
    scenario_adapters()
    scenario_decisions()
    scenario_hardware()
    scenario_retrieval_router()
    await scenario_custom_http_ask()
    await scenario_portable()
    scenario_markers()

    bad = [r for r in ROWS if not r[1]]
    print("\n" + "-" * 72)
    print(f"  合计 {len(ROWS)} 项｜PASS {len(ROWS) - len(bad)}｜FAIL {len(bad)}")
    if bad:
        for name, _ok, detail in bad:
            print(f"  FAIL: {name} {detail}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
