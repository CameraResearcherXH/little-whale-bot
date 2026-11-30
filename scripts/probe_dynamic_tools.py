#!/usr/bin/env python3
"""动态工具调用验收探针（2026-11-30）。

只验证「检索 → 挂工具 → 模型自己选工具」这条链路：
  · 不走 call_llm（避开预算刹车、不写记忆、不发群消息）；
  · 不执行任何工具 handler（避免真发消息/真下载）；
  · 每条样例用 llm.tools_for 现场动态取 top-K，再用同一 provider 调一次模型，
    看它选的工具名和参数。

用法（服务器一次性容器，注入 .env 拿模型配置）：
    docker run --rm --env-file /home/admin/qq-grok-bot/.env \
        -v /tmp/simroot:/app -w /app --entrypoint python qq-grok-bot-bot \
        scripts/probe_dynamic_tools.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import nonebot

nonebot.init()

import httpx

# 按 bot.py 的方式加载全部插件：探针要看到和线上同一份工具注册表。
from services.config import NODE_COMPUTE, CODE_AGENT
_SKIP_WHEN_NO_NODE = {"draw", "song_cover"}
_SKIP_ALWAYS = {"self_tools"} if CODE_AGENT == "harness" else set()
for _p in sorted(Path("plugins").iterdir()):
    if not _p.is_dir() or _p.name == "third" or _p.name.startswith((".", "_")):
        continue
    if not (_p / "__init__.py").exists():
        continue
    if not NODE_COMPUTE and _p.name in _SKIP_WHEN_NO_NODE:
        continue
    if _p.name in _SKIP_ALWAYS:
        continue
    nonebot.load_plugin(f"plugins.{_p.name}")
nonebot.load_plugins("plugins/third")

from services import llm
from services.config import (PROXY, ROLEPLAY_API_KEY, ROLEPLAY_BASE_URL,
                             ROLEPLAY_MAX_TOKENS, ROLEPLAY_MAX_TOKENS_FIELD,
                             ROLEPLAY_MODEL)

SK = "group_100000016"

# 探针容器里没有算力机心跳，sing/video 会被「算力机离线」摘掉；
# 这里只放开可用性评估检索与模型选择，handler 一律不执行（不会真发歌/真下载）。
llm.set_availability(lambda name: (True, ""))

# (kind, 样例消息, 期望工具或 None=不该硬调工具[, 会话 key])
CASES = [
    ("command", "来一首周杰伦的稻香", "sing"),
    ("ask", "这图哪来的", "vision_source"),
    ("ask", "你还记得我上次跟你说的那件事吗", "recall"),
    ("command", "帮我记住：老王其实喜欢喝美式咖啡", "remember"),
    ("command", "今天运势怎么样", "daily_luck"),
    ("command", "摸摸我的头", "petpet"),
    # 2026-11-30 工具组：算数 / 文档 / 代码 / 自造工具
    ("command", "帮我算一下 123 乘 456 等于多少", "calc"),
    ("ask", "帮我读一下 data/uploads/20261130/report.pdf 里面讲了什么", "doc_read"),
    ("ask", "帮我看看这段代码有没有 bug：def f(: pass", "code_analyze"),
    # 自造工具是 private-only（SELF_TOOL_EXEC_SCOPE 默认 private）
    ("ask", "查一下明天北京天气怎么样", "mytool_weather", "private_1"),
    ("vent", "今天好累啊", None),
]


async def probe(query: str, kind: str, key: str = SK) -> dict:
    tools = llm.tools_for(key, query, kind=kind)
    names = [(s.get("function") or {}).get("name") for s in tools]
    msgs = [
        {"role": "system",
         "content": "你在群里聊天。需要工具就调用工具，不需要就直接说话；"
                    "只输出这一次的内容，不要解释。"},
        {"role": "user", "content": query},
    ]
    payload = {
        "model": ROLEPLAY_MODEL,
        "messages": msgs,
        "temperature": 1.0,
        ROLEPLAY_MAX_TOKENS_FIELD: min(300, int(ROLEPLAY_MAX_TOKENS or 300)),
        "tools": tools,
        "tool_choice": "auto",
    }
    headers = {"Authorization": f"Bearer {ROLEPLAY_API_KEY}",
               "Content-Type": "application/json"}
    kwargs = {"timeout": 60}
    if PROXY:
        kwargs["proxy"] = PROXY
    async with httpx.AsyncClient(**kwargs) as client:
        r = await client.post(f"{ROLEPLAY_BASE_URL}/chat/completions",
                              headers=headers, json=payload)
        r.raise_for_status()
        j = r.json()
    msg = j["choices"][0]["message"]
    calls = []
    for c in (msg.get("tool_calls") or []):
        fn = c.get("function") or {}
        calls.append({"name": fn.get("name"),
                      "args": str(fn.get("arguments") or "")[:120]})
    return {"tools": names, "calls": calls,
            "text": str(msg.get("content") or "")[:80],
            "usage": j.get("usage") or {}}


async def main() -> int:
    print("REGISTRY",
          sorted((s.get("function") or {}).get("name") for s in llm.TOOLS_SPEC))
    total = 0
    verdicts = 0
    total_cases = len(CASES) + 1          # +1 = 写前查重
    for case in CASES:
        kind, q, want = case[0], case[1], case[2]
        key = case[3] if len(case) > 3 else SK
        t0 = time.time()
        try:
            res = await probe(q, kind, key)
        except Exception as e:
            print("PROBE_FAIL", repr(q), type(e).__name__,
                  str(e)[:160])
            continue
        u = res["usage"]
        total += int(u.get("total_tokens") or 0)
        picked = [c["name"] for c in res["calls"]]
        ok = (want in picked) if want else True
        verdicts += 1 if ok else 0
        print("PROBE", repr(q), "kind=%s" % kind, "%.1fs" % (time.time() - t0))
        print("   dynamic_tools =", res["tools"])
        print("   model_calls   =", json.dumps(res["calls"], ensure_ascii=False))
        print("   text          =", res["text"] or "—")
        print("   tokens        =", u.get("total_tokens"), "| expect =", want,
              "| hit =", ok)

    # 已有能力不许自己写：用线上真实注册表验一次查重（拒写路径不落盘）
    from plugins import self_tools as ST
    _old = ST.SELF_TOOL_OWNER_ONLY
    ST.SELF_TOOL_OWNER_ONLY = False
    try:
        r = await ST._tool_write({
            "name": "read_pdf", "code": "print('hi')",
            "description": "读取 PDF 文件的文字并总结", "keywords": "pdf 文档 读取",
        })
    finally:
        ST.SELF_TOOL_OWNER_ONLY = _old
    guard_ok = r.startswith("没写") and "doc_read" in r
    verdicts += 1 if guard_ok else 0
    print("GUARD", guard_ok, r[:110])

    print("PROBE_TOTAL_TOKENS", total, "| verdicts %d/%d" % (verdicts, total_cases))
    print("PROBE_FAILS", total_cases - verdicts)
    if verdicts == total_cases:
        print("PROBE_OK")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
