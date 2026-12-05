#!/usr/bin/env python3
# scripts/test_subagent_degrade.py
"""子 agent 降级 + 汇报的回归测试（2026-12-05 用户要求）。

用户：「每个子 agent 都要有降级功能，比如处理失败或者处理完成后卡在哪里，
      要对主 LLM 有个汇报。否则如果某个用户某些子 agent 没部署，
      任务过去之后永远阻塞了。另外上一个问题用了正则去匹配，这样很粗糙，
      建议还是搞个打分，不要硬逻辑。」

这里验四件事：
  1. 卡死的子 agent（模拟「对端没部署」：连接建立了但永远不回）→ 到点被掐断，
     不阻塞整轮；
  2. 抛异常的子 agent → 不往外炸，变成一句【工具失败】回给模型；
  3. 失败/超时写进汇报单，`subagent.render()` 能渲染成 prompt 段；
  4. 回忆型问题改成**打分**后，阈值判断是否符合直觉（不再正则硬匹配）。

用法：
    docker exec -it qq-grok-bot python scripts/test_subagent_degrade.py
"""
from __future__ import annotations

import asyncio
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

KEY = "group_test_degrade"
_fails: list = []


def ok(msg: str) -> None:
    print(f"  ✅ {msg}")


def bad(msg: str) -> None:
    _fails.append(msg)
    print(f"  ❌ {msg}")


async def main() -> int:
    import nonebot
    try:
        nonebot.init()
    except Exception:
        pass

    from services import llm, subagent

    print("=" * 68)
    print("  子 agent 降级 / 汇报 / 回忆打分")
    print("=" * 68)

    # ---------- 0. 把超时压到 2s，测试才跑得完 ----------
    _real_f = llm.tuning.f

    class _FastTuning:
        def f(self, k):
            return {"SUBAGENT_TIMEOUT": 2.0,
                    "SUBAGENT_HOLD_TIMEOUT": 3.0}.get(k, _real_f(k))

        def i(self, k):
            return llm.tuning.i(k) if hasattr(llm.tuning, "i") else 3

        def __getattr__(self, name):
            return getattr(llm.tuning, name)

    llm.tuning = _FastTuning()
    subagent.tuning = llm.tuning

    # ---------- 1. 注册三个假子 agent ----------
    async def _hang(_args):
        await asyncio.sleep(60)          # 模拟「对端没部署，永远不回」
        return "不该走到这里"

    async def _boom(_args):
        raise ConnectionError("算力机 127.0.0.1:8001 拒绝连接")

    async def _fine(_args):
        return "画好了：/tmp/a.png"

    for name, h in (("hang_tool", _hang), ("boom_tool", _boom), ("ok_tool", _fine)):
        llm.register_tool({"type": "function",
                           "function": {"name": name, "description": name,
                                        "parameters": {"type": "object",
                                                       "properties": {}}}},
                          h, scope=("group",))

    subagent.begin(KEY)
    llm.set_tool_context(bot=None, event=types.SimpleNamespace(
        group_id=900000123, message_id=1, user_id=10001, self_id=900000999),
        speaker_qq="10001", speaker_name="阿明", addressed=True)

    # ---------- 2. 卡死 ----------
    print("\n[1] 卡死的子 agent（sleep 60，超时 2s）")
    t0 = time.time()
    out = await llm._run_tool_calls([{"id": "c1", "type": "function",
                                      "function": {"name": "hang_tool",
                                                   "arguments": "{}"}}], key=KEY)
    el = time.time() - t0
    txt = str((out[0] or {}).get("content") or "")
    print(f"    耗时 {el:.1f}s｜回填：{txt[:90]}")
    ok(f"没阻塞（{el:.1f}s < 5s）") if el < 5 else bad(f"还是阻塞了 {el:.1f}s")
    ok("回了【工具失败】") if "工具失败" in txt and "超时" in txt else bad(f"回填不对：{txt}")

    # ---------- 3. 抛异常 ----------
    print("\n[2] 抛异常的子 agent")
    out = await llm._run_tool_calls([{"id": "c2", "type": "function",
                                      "function": {"name": "boom_tool",
                                                   "arguments": "{}"}}], key=KEY)
    txt = str((out[0] or {}).get("content") or "")
    print(f"    回填：{txt[:90]}")
    ok("异常被兜住，变成【工具失败】") if "工具失败" in txt else bad(f"回填不对：{txt}")

    # ---------- 4. 正常的不该被误报 ----------
    print("\n[3] 正常子 agent")
    out = await llm._run_tool_calls([{"id": "c3", "type": "function",
                                      "function": {"name": "ok_tool",
                                                   "arguments": "{}"}}], key=KEY)
    txt = str((out[0] or {}).get("content") or "")
    print(f"    回填：{txt[:60]}")
    ok("正常返回") if "画好了" in txt else bad(f"正常工具被吞了：{txt}")

    # ---------- 5. 汇报单 ----------
    print("\n[4] 给主 LLM 的汇报单")
    rep = subagent.render(KEY)
    print("    " + rep.replace("\n", "\n    ")[:400])
    ok("含超时条目") if "超时" in rep else bad("汇报单里没有超时")
    ok("含失败条目") if "失败" in rep else bad("汇报单里没有失败")
    ok("没把成功也报上去") if "ok_tool" not in rep else bad("成功也被报上去了")
    ok("有「别装做成了」的约束") if "别装" in rep else bad("缺少约束句")

    # ---------- 6. 卡住检测 ----------
    print("\n[5] 卡住检测（watch_loop 的判定逻辑）")
    subagent.begin("group_stall")
    _task = asyncio.create_task(subagent.run(
        "slow_draw", asyncio.sleep(30), timeout=30, key="group_stall"))
    await asyncio.sleep(0.1)
    _inf = subagent.inflight()
    ok(f"在跑的子任务可见：{_inf}") if _inf else bad("inflight 看不到在跑的任务")
    subagent.report("group_stall", "slow_draw", "卡住", "已跑 61s 还没回", 61000)
    ok("「卡住」能写进汇报单") if "卡住" in subagent.render("group_stall") \
        else bad("「卡住」没进汇报单")
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass

    # ---------- 7. 回忆型问题打分 ----------
    print("\n[6] 回忆型问题打分（替代正则）")
    cases = [("今天吃啥", False), ("哈哈哈", False), ("帮我看下这个图", False),
             ("晚上开黑吗", False), ("我刚才说我猫叫什么来着？", True),
             ("之前那个键盘多少钱", True), ("还记得昨天那个事吗", True),
             ("上次说的那家店在哪", True)]
    for text, want in cases:
        s = llm.recall_score(text)
        got = llm._looks_like_recall(text)
        flag = "✅" if got == want else "❌"
        print(f"    {flag} {s:>2} 分 → {got!s:<5} | {text}")
        if got != want:
            _fails.append(f"打分判定错：{text}（{s} 分 → {got}）")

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
