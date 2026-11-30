#!/usr/bin/env python3
"""工具唤醒（wake）验收探针（2026-11-30）。

两段：
  A. 假模型（不发网络请求、0 token）：验证「模型停在文字上 → 注入 wake 指令 →
     再跑一轮」确实发生，且只续 WAKE_MAX 次，不会无限续。
  B. 真模型（PROBE_REAL=1）：在私聊会话里让她自己写一个小工具 rev_str，
     看她会不会被自动续到「跑通 + 汇报」；检查 tools/ 与 runs/ 落盘。

用法（服务器一次性容器）：
    docker run --rm --network host --env-file /tmp/probe.env \
        -e PROBE_REAL=1 -v /tmp/simroot:/app -w /app \
        --entrypoint python qq-grok-bot-bot scripts/probe_wake.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import nonebot

nonebot.init()

import httpx as real_httpx

from services import llm

FAILS: list = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" → {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


class _Resp:
    def __init__(self, j: dict):
        self._j = j

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._j


class _FakeClient:
    posts: list = []
    script: list = []

    def __init__(self, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeClient.posts.append(json or {})
        return _Resp(_FakeClient.script.pop(0))


class _FakeHttpx:
    AsyncClient = _FakeClient


def _resp_calls(name: str) -> dict:
    return {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": "c1", "type": "function",
         "function": {"name": name, "arguments": "{}"}}]}}], "usage": {}}


def _resp_text(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}], "usage": {}}


async def part_fake() -> None:
    real_httpx_mod = llm.httpx
    real_wake = llm.WAKE_MAX
    real_mode = llm.BOT_MODE
    try:
        llm.BOT_MODE = "chat"          # 无 .env 时默认 mock，会绕过 HTTP 直接返回

        async def _probe_a(args: dict) -> str:
            llm.TOOL_CTX["wake_text"] = "立刻调用 wake_probe_b，然后一句话报告"
            return "A 做完了。"

        async def _probe_b(args: dict) -> str:
            return "B 也做完了。"

        _spec = lambda n: {"type": "function", "function": {  # noqa: E731
            "name": n, "description": "wake 探针", "parameters": {
                "type": "object", "properties": {}}}}
        llm.register_tool(_spec("wake_probe_a"), _probe_a, scope=("private",))
        llm.register_tool(_spec("wake_probe_b"), _probe_b, scope=("private",))

        llm.RET_TOOLS_TOP = 0
        llm.WAKE_MAX = 1
        llm.httpx = _FakeHttpx
        _FakeClient.posts = []
        _FakeClient.script = [
            _resp_calls("wake_probe_a"),   # 第 1 轮：调工具 A（留下 wake）
            _resp_text("先这样吧"),          # 第 2 轮：模型想停 → 应被唤醒
            _resp_text("done"),            # 第 3 轮：续跑后的答复
            _resp_text("never"),           # 不该被用到
        ]
        llm.TOOL_CTX.clear()
        llm.TOOL_CTX.update({"speaker_qq": "1", "addressed": True, "turn_id": "fake"})
        reply, _silent = await llm.call_llm("private_1", "随便聊一句")

        check("假模型：wake 多跑了一轮", len(_FakeClient.posts) == 3,
              f"posts={len(_FakeClient.posts)}")
        last_user = ""
        for m in (_FakeClient.posts[-1].get("messages") or []) if _FakeClient.posts else []:
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")
        check("假模型：续跑请求带 wake 指令",
              "继续往下做" in last_user and "wake_probe_b" in last_user,
              last_user[-80:])
        check("假模型：最终答复来自续跑", reply == "done", repr(reply))
    finally:
        llm.httpx = real_httpx_mod
        llm.WAKE_MAX = real_wake
        llm.BOT_MODE = real_mode


async def part_real() -> None:
    # 按 bot.py 的方式加载全部插件（恢复真实的工具注册表 + 自造工具）
    from services.config import NODE_COMPUTE, CODE_AGENT
    _skip_node = {"draw", "song_cover"}
    _skip_always = {"self_tools"} if CODE_AGENT == "harness" else set()
    for _p in sorted(Path("plugins").iterdir()):
        if not _p.is_dir() or _p.name == "third" or _p.name.startswith((".", "_")):
            continue
        if not (_p / "__init__.py").exists():
            continue
        if not NODE_COMPUTE and _p.name in _skip_node:
            continue
        if _p.name in _skip_always:
            continue
        nonebot.load_plugin(f"plugins.{_p.name}")
    nonebot.load_plugins("plugins/third")

    from services.access import OWNER_QQ
    check("真模型：拿到主人 QQ（不打印值）", bool(OWNER_QQ))

    llm.RET_TOOLS_TOP = 0          # 私聊全挂，保证 self_tool_write 可见
    llm.set_availability(lambda name: (True, ""))
    llm.TOOL_CTX.clear()
    llm.TOOL_CTX.update({"speaker_qq": OWNER_QQ, "speaker_name": "主人",
                         "addressed": True, "turn_id": "probe_wake_real"})
    t0 = time.time()
    try:
        reply, _silent = await llm.call_llm(
            f"private_{OWNER_QQ}",
            "你自己写一个把字符串倒过来的小工具：名字叫 rev_str，用户说「反转 / 倒序」"
            "字符串时用。写完跑一次测通，然后把结果告诉我。")
    except Exception as e:
        check("真模型：call_llm 跑完", False, f"{type(e).__name__}: {e}")
        return
    print(f"REPLY[{time.time() - t0:.1f}s] {str(reply)[:200]}")

    tools = ROOT / "data" / "self_tools"
    py = tools / "tools" / "rev_str.py"
    meta = tools / "tools" / "rev_str.meta.json"
    log = tools / "runs" / "rev_str.log"
    check("真模型：工具写入", py.exists(), str(py))
    kw = ""
    if meta.exists():
        import json
        try:
            kw = str(json.loads(meta.read_text(encoding="utf-8")).get("keywords") or "")
        except Exception:
            pass
    check("真模型：meta 带 keywords", bool(kw), kw)
    check("真模型：被续到至少跑过一次（runs log）", log.exists(), str(log))
    check("真模型：最终有汇报文字", bool(str(reply).strip()), repr(reply)[:80])


async def main() -> int:
    await part_fake()
    if os.getenv("PROBE_REAL") == "1":
        await part_real()
    else:
        print("SKIP real part（PROBE_REAL != 1）")
    print("\nWAKE_PROBE_FAILS", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
