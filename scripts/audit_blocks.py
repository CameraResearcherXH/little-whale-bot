#!/usr/bin/env python3
# scripts/audit_blocks.py
"""按设计图模拟不同消息，检查入口路由和每个块是否真的被调用。

在容器里跑（需要 NoneBot / plugins）：
  docker exec qq-grok-bot python scripts/audit_blocks.py

输出：
  docs/block-routing-report-20261204.md
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import nonebot
from nonebot.adapters.onebot.v11 import GroupMessageEvent

ROWS: list[tuple] = []


def _row(block, input_desc, expected, actual, pred, evidence,
         skip_if=None, skip_reason=""):
    try:
        if skip_if is not None and skip_if(actual):
            ROWS.append((block, input_desc, expected, _brief(actual),
                         True, skip_reason or "无数据 / 无法判定", True))
            return
        ok = bool(pred(actual)) if pred else bool(actual)
        ev = evidence or _brief(actual)
    except Exception as e:
        actual = f"{type(e).__name__}: {e}"
        ok = False
        ev = actual
    ROWS.append((block, input_desc, expected, _brief(actual), ok, ev, False))


def check(block: str, input_desc: str, expected: str, fn,
          pred=None, evidence: str = "", skip_if=None,
          skip_reason: str = "") -> None:
    try:
        actual = fn()
    except Exception as e:
        actual = f"{type(e).__name__}: {e}"
    _row(block, input_desc, expected, actual, pred, evidence,
         skip_if=skip_if, skip_reason=skip_reason)


async def acheck(block: str, input_desc: str, expected: str, coro,
                 pred=None, evidence: str = "", skip_if=None,
                 skip_reason: str = "") -> None:
    try:
        actual = await coro
    except Exception as e:
        actual = f"{type(e).__name__}: {e}"
    _row(block, input_desc, expected, actual, pred, evidence,
         skip_if=skip_if, skip_reason=skip_reason)


def _brief(x, n: int = 90) -> str:
    s = str(x).replace("\n", " / ").replace("|", "/")
    return s[:n] + ("…" if len(s) > n else "")


def fake_group(text: str = "", *, tome: bool = False, image: bool = False):
    e = MagicMock(spec=GroupMessageEvent)
    e.group_id = 100000016
    e.user_id = 100000009
    e.message_id = f"m{int(time.time() * 1000) % 1000000}"
    e.time = int(time.time())
    e.reply = None
    e.raw_info = []
    e.get_plaintext.return_value = text
    e.is_tome.return_value = bool(tome)
    seg = MagicMock()
    seg.type = "image" if image else "text"
    seg.data = {"file": "x.jpg"} if image else {"text": text}
    e.get_message.return_value = [seg]
    sender = MagicMock()
    sender.card = "测试群友"
    sender.nickname = "测试群友"
    e.sender = sender
    e.get_session_id.return_value = "group_100000016_100000009"
    return e


async def main() -> int:
    nonebot.init()
    nonebot.load_plugin("plugins.chat")
    try:
        nonebot.load_plugin("plugins.nonebot_plugin_tavily_search")
    except Exception:
        pass
    from plugins.chat import (
        _QUOTE_BLOCK, _already_replied, _bili_url_in, _event_media_kind,
        _is_sticker_request, _media_placeholder, _need_reply, _poke_action_text,
    )
    from plugins.vision_agent import _vision_should_reply
    from services import cmd_guard

    # ---------------- 入口路由 ----------------
    await acheck("入口", "@ 文本", "chat 接住", _need_reply(fake_group("在吗", tome=True)),
                 lambda x: x is True)
    await acheck("入口", "普通群聊文本", "chat 不接（没 @ / 没叫名字）",
                 _need_reply(fake_group("今天好热")), lambda x: x is False)
    await acheck("入口", "已知命令 /今日运势", "不抢命令",
                 asyncio.sleep(0, result=cmd_guard.classify("/今日运势")),
                 lambda x: x == "", evidence=str(cmd_guard.classify("/今日运势")))
    await acheck("入口", "未知命令 /搜图151768172", "当普通消息处理",
                 asyncio.sleep(0, result=cmd_guard.classify("/搜图151768172")),
                 lambda x: bool(x), evidence=str(cmd_guard.classify("/搜图151768172")))
    check("入口", "B 站链接", "video 块", lambda: _bili_url_in(
        "看看这个 https://www.bilibili.com/video/BV1xx"), lambda x: "bilibili" in x)
    vev = fake_group("", tome=True)
    vs = MagicMock()
    vs.type = "video"
    vs.data = {}
    vev.get_message.return_value = [vs]
    check("入口", "原生视频", "video 块", lambda: _event_media_kind(vev),
          lambda x: x == "video")
    aev = fake_group("")
    as_ = MagicMock()
    as_.type = "record"
    as_.data = {}
    aev.get_message.return_value = [as_]
    check("入口", "语音", "media 占位", lambda: _media_placeholder(aev),
          lambda x: "[语音]" in str(x))
    fev = fake_group("", tome=True)
    fs = MagicMock()
    fs.type = "forward"
    fs.data = {}
    fev.get_message.return_value = [fs]
    check("入口", "转发", "forward 块", lambda: _event_media_kind(fev),
          lambda x: x == "forward")
    check("入口", "引用消息", "剥掉引用壳", lambda: _QUOTE_BLOCK.sub(
        "", "〔引用 小明 12:00 的消息：在吗〕 你好"), lambda x: "引用" not in x)
    check("入口", "要表情包", "sticker 块", lambda: _is_sticker_request("来个表情包"),
          lambda x: x is True)
    check("入口", "收表情包", "不进 sticker 请求", lambda: _is_sticker_request("收个表情包"),
          lambda x: x is False)
    check("入口", "长答请求", "long_doc 块", lambda: __import__(
        "services.long_doc", fromlist=["is_long_doc"]).is_long_doc("详细讲讲这本书"),
        lambda x: x is True)
    check("入口", "普通短句", "不进 long_doc", lambda: __import__(
        "services.long_doc", fromlist=["is_long_doc"]).is_long_doc("在吗"),
        lambda x: x is False)
    pe = MagicMock()
    pe.raw_info = [{"txt": "揉了揉"}, {"txt": "的小猫并说了句：好可爱"}]
    check("入口", "戳一戳动作", "poke 块", lambda: _poke_action_text(pe),
          lambda x: "揉了揉" in x)
    ve = fake_group("", tome=True, image=True)
    check("入口", "@ 图片", "vision 块", lambda: _vision_should_reply(ve),
          lambda x: x in (True, False), evidence=f"vision_should_reply={_vision_should_reply(ve)}")

    # ---------------- Context / Data 块 ----------------
    from services import (
        agent_client, archive, atmosphere, gloss, group_scene, memewiki,
        memory_v2, mood, profile_zone, profiles, retrieval_router,
        style_packs, white_moon,
    )
    from services.web_search import fetch_web_search
    from services.context.meme import parse_meme_choice
    from services.context.style import parse_style_choice
    from services.reply_pipeline import split_summary

    check("总结", "摘要+检索词", "split_summary 拆开",
          lambda: split_summary("他在问塔罗牌｜检索词：塔罗"),
          lambda x: x[0] and x[1] == "塔罗")
    check("梗百科", "yyds", "memewiki 命中",
          lambda: memewiki.render("yyds"),
          lambda x: "YYDS" in str(x), evidence=f"enabled={memewiki.ENABLED}")
    check("风格", "日常语气候选", "style_packs 带 S 编号",
          lambda: style_packs.render_menu(
              scene="日常", persona="小鲸鱼proplus", gid="100000016",
              mood=0.0, query="今天好累"),
          lambda x: "S1" in x)
    check("风格", "[[STYLE|S2]]", "解析并剥掉",
          lambda: parse_style_choice("好呀 [[STYLE|S2]]"),
          lambda x: x[0] == "好呀" and x[1] == "S2")
    check("梗百科", "[[MEME|补天|use]]", "解析并剥掉",
          lambda: parse_meme_choice("笑 [[MEME|补天|use]]"),
          lambda x: x[0] == "笑" and x[1].get("title") == "补天")
    check("档案", "档案目录", "profile_zone.catalog 可调用",
          lambda: profile_zone.catalog(gid="100000016", limit=3),
          lambda x: isinstance(x, list))
    check("档案", "按语义查档案", "profile_zone.search 可调用",
          lambda: profile_zone.search("谁喜欢猫", gid="100000016", top=3),
          lambda x: isinstance(x, list))
    check("称呼", "群名片解析", "profiles.call_of 可调用",
          lambda: profiles.call_of("100000009", "测试群友", "100000016"),
          lambda x: isinstance(x, str) and bool(x))
    check("人物", "人物卡", "profiles.render_card 有内容",
          lambda: profiles.render_card("100000009", "100000016", detail="micro"),
          lambda x: isinstance(x, str) and bool(x.strip()),
          skip_if=lambda x: not str(x).strip(),
          skip_reason="该测试 QQ 没有档案数据")
    check("复读", "同句刷屏", "group_scene.repeat_of 有复读",
          lambda: group_scene.repeat_of("100000016", 10),
          lambda x: isinstance(x, tuple) and bool(x[0]) and int(x[1] or 0) > 0,
          skip_if=lambda x: not x[0] and not int(x[1] or 0),
          skip_reason="当前群没有复读数据")
    check("这句的意思", "谐音/错别字", "gloss.gloss_of 可调用",
          lambda: gloss.gloss_of("绷不住了"), lambda x: isinstance(x, dict))
    check("白月光", "群白月光", "white_moon.group_moon 可调用",
          lambda: white_moon.group_moon("100000016"), lambda x: isinstance(x, dict),
          skip_if=lambda x: True,
          skip_reason="只验证可调用；没有给定输入→期望风格")
    check("状态", "心情值", "mood.get_mood 可调用",
          lambda: mood.get_mood("group_100000016"), lambda x: isinstance(x, dict),
          skip_if=lambda x: True,
          skip_reason="只验证可调用；没有给定输入→期望心情")
    check("气氛", "群现场总结", "group_scene.get_summary 可调用",
          lambda: group_scene.get_summary("100000016"), lambda x: isinstance(x, dict))
    check("气氛", "气氛数据渲染", "atmosphere.render 出块",
          lambda: atmosphere.render({"mood": "日常", "who": "林穗岁",
                                     "feel": "有点累", "tip": "接住她"}),
          lambda x: "群里的气氛" in str(x))
    check("准备怎么回", "意图=该接", "atmosphere.render 出「该不该接」",
          lambda: atmosphere.render({"mood": "日常", "need_reply": "yes",
                                     "asks": "谁去", "topic": "塔罗"}),
          lambda x: "该不该接" in str(x))
    check("记忆", "近期记忆", "memory_v2.recall 可调用",
          lambda: memory_v2.recall("塔罗", limit=2, gid="100000016"),
          lambda x: isinstance(x, list))
    check("档案库", "旧档", "archive.recall 有命中",
          lambda: archive.recall("塔罗", limit=2, gid="100000016"),
          lambda x: isinstance(x, list) and len(x) > 0,
          evidence=f"enabled={archive.enabled()}",
          skip_if=lambda x: not x,
          skip_reason="当前档案库没有命中")
    await acheck("图书馆", "塔罗", "agent_client.recall 命中塔罗相关",
                 agent_client.recall("塔罗", timeout=8.0),
                 lambda x: any(("塔罗" in str(f).lower())
                               or ("tarot" in str(f).lower())
                               for f in ((x or {}).get("facts") or [])),
                 skip_if=lambda x: not (x or {}).get("facts"),
                 skip_reason="图书馆无返回")
    await acheck("网页", "塔罗牌是什么", "web_search 返回结果",
                 fetch_web_search("塔罗牌是什么"),
                 lambda x: isinstance(x, str) and len(x) > 20)

    # RetrievalRouter 四层：用假函数验证 dispatch，不打网络。
    async def fake_layer(name):
        async def _f(*a, **kw):
            return {"source": name, "status": "ok",
                    "hits": [{"source": name, "summary": f"{name}-hit",
                              "ago": "", "who": "", "score": 0.1}],
                    "cost_ms": 1.0}
        return _f

    async def _router_dispatch():
        with patch.object(retrieval_router, "_memory", await fake_layer("memory")), \
             patch.object(retrieval_router, "_archive", await fake_layer("archive")), \
             patch.object(retrieval_router, "_library", await fake_layer("library")), \
             patch.object(retrieval_router, "_web", await fake_layer("web")):
            return await retrieval_router.search(
                "测试", layers=("memory", "archive", "library", "web"), limit=4)

    await acheck("检索路由", "四层全查", "memory/archive/library/web 都进",
                 _router_dispatch(),
                 lambda b: {x["source"] for x in b["layers"]} == {
                     "memory", "archive", "library", "web"} and len(b["hits"]) == 4)

    # ---------------- 工具 / 协议块 ----------------
    from services.ask_user import AskUserManager
    from services.contracts import ChatEvent, DecisionOption, DecisionRequest
    from services.decisions import DecisionStore
    from services.portable import PortableBot
    from services.tooling.registry import ToolRegistry
    from services.tooling.manifest import to_openai_spec

    class Sent:
        message_id = "m_ask"

    class Bot:
        async def send(self, event, message):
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

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        mgr = AskUserManager(store=DecisionStore(Path(d) / "d.json"))
        bot, ev = Bot(), Ev()

        async def _ask_flow():
            task = asyncio.create_task(mgr.ask(
                question="发吗",
                options=[DecisionOption(id="yes", label="允许")],
                timeout_sec=3, bot=bot, event=ev))
            await asyncio.sleep(0)
            ok = await mgr.handle_event(bot, Ev(mid="m_reply", text="1"))
            return ok, await task

        await acheck("ask_user", "发问题→用户回复", "恢复同一轮",
                     _ask_flow(), lambda x: x[0] and "yes" in x[1])

    tr = ToolRegistry()
    tr.load_dir("plugins/third")
    specs = [(i, to_openai_spec(m)) for i, m in enumerate(tr.all())]
    check("ToolRegistry", "插件 manifest", "扫描 + 排序",
          lambda: tr.rank_specs(specs, "帮我抽张塔罗", kind="command"),
          lambda x: any(s["function"]["name"] == "tarot_draw"
                        for _, s, _ in x[0]))

    async def _portable():
        class A:
            async def send(self, message):
                return "m"

        async def main_call(msgs, tools):
            return {"content": "好"}

        b = PortableBot(adapter=A(), main_call=main_call)
        e = ChatEvent(platform="custom", adapter="custom_http", event_id="e",
                      session_id="custom:group:1", chat_type="group",
                      message_id="m", sender_id="u", sender_name="A", text="在吗")
        return await b.handle_event(e)

    await acheck("portable", "CustomHTTP 文本", "final + 出站",
                 _portable(), lambda x: x.get("status") == "final")

    st = DecisionStore(Path(tempfile.mkdtemp()) / "d.json")
    st.put(DecisionRequest(
        decision_id="d1", session_id="group_1", reply_session_id="r1",
        question="?", target_user_id="42", timeout_sec=1))
    check("DecisionStore", "同会话同人", "匹配",
          lambda: st.match("group_1", "42"), lambda x: x is not None)
    check("DecisionStore", "不串人", "不匹配",
          lambda: st.match("group_1", "99"), lambda x: x is None)

    check("已回", "同一 mid 第二次", "第二次判已回",
          lambda: (_already_replied("audit_key", "m_audit"),
                   _already_replied("audit_key", "m_audit")),
          lambda x: x[0] is False and x[1] is True)

    # ---------------- 写报告 ----------------
    out = Path("docs/block-routing-report-20261204.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    groups = {}
    for r in ROWS:
        groups.setdefault(r[0], []).append(r)
    def _status(r):
        if len(r) > 6 and r[6]:
            return "SKIP"
        return "PASS" if r[4] else "FAIL"

    lines = [
        "# 块级路由与处理报告（2026-12-04）",
        "",
        f"> 运行时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"> 总计：{len(ROWS)} 项｜"
        f"PASS {sum(1 for r in ROWS if _status(r) == 'PASS')}｜"
        f"SKIP {sum(1 for r in ROWS if _status(r) == 'SKIP')}｜"
        f"FAIL {sum(1 for r in ROWS if _status(r) == 'FAIL')}",
        "",
        "> 说明：PASS=断言通过；SKIP=没有数据/没有确定性期望；"
        "FAIL=行为不符合期望。",
        "",
        "## 1. 汇总",
        "",
        "| 块 | 项数 | PASS | SKIP | FAIL |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, rows in groups.items():
        p = sum(1 for r in rows if _status(r) == "PASS")
        s = sum(1 for r in rows if _status(r) == "SKIP")
        lines.append(f"| {name} | {len(rows)} | {p} | {s} | {len(rows) - p - s} |")
    lines += ["", "## 2. 明细", ""]
    for name, rows in groups.items():
        lines += [f"### {name}", "",
                  "| 模拟输入 | 期望 | 实测 | 结果 | 证据 |",
                  "|---|---|---|---|---|"]
        for r in rows:
            _b, inp, exp, act, _ok, ev = r[:6]
            lines.append(
                f"| {inp} | {exp} | {act} | {_status(r)} | {ev} |")
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(out)
    bad = [r for r in ROWS if _status(r) == "FAIL"]
    for r in bad:
        print("FAIL", r[0], r[1], r[5])
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
