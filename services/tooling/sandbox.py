"""可选的工具子进程隔离。

适用边界：
  · 只适合 **无状态** python 工具：handler(args) -> 可 JSON 化的结果；
  · 需要 bot/event/TOOL_CTX 的有状态工具不要标 sandbox=true；
  · 子进程只拿到 args 和最小上下文，不继承 API key / bot token。

开关：
  · plugin.toml 的 [[tools]] 写 `sandbox = true`；
  · PLUGIN_ISOLATE=1（默认）；=0 时回退主进程。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from ..contracts import ToolContext, ToolManifest, ToolResult

_MARK = "__TOOL_RESULT__"
_MAX_OUTPUT = 64 * 1024

_CHILD = r"""
import asyncio, importlib, inspect, json, os, sys, traceback
try:
    payload = json.load(sys.stdin)
    handler = str(payload.get("handler") or "")
    args = payload.get("args") or {}
    if ":" not in handler:
        raise RuntimeError("bad handler")
    mod_name, fn_name = handler.split(":", 1)
    fn = getattr(importlib.import_module(mod_name), fn_name)
    result = fn(args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, dict) and any(
            k in result for k in ("status", "summary", "data", "error")):
        out = result
    elif isinstance(result, dict):
        out = {"status": "ok", "summary": json.dumps(result, ensure_ascii=False)[:2000],
               "data": result}
    elif isinstance(result, (list, tuple)):
        out = {"status": "ok", "summary": "；".join(str(x) for x in result)[:2000],
               "data": {"items": list(result)}}
    else:
        out = {"status": "ok", "summary": str(result)[:2000]}
except Exception as e:
    out = {"status": "failed", "summary": "sandbox failed",
           "error": type(e).__name__ + ": " + str(e),
           "trace": traceback.format_exc()[-1000:]}
sys.stdout.write("\n" + %r + json.dumps(out, ensure_ascii=False) + "\n")
""" % _MARK


def enabled() -> bool:
    try:
        from core import tuning
        v = str(tuning.raw("PLUGIN_ISOLATE") or "1").strip().lower()
    except Exception:
        v = os.getenv("PLUGIN_ISOLATE", "1").strip().lower()
    return v not in ("0", "false", "off", "no")


def _clean_env() -> dict:
    """只给子进程最小环境，避免把 .env 里的 token 全带过去。"""
    keep = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    root = str(Path.cwd())
    old = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root + (os.pathsep + old if old else "")
    env["PYTHONUNBUFFERED"] = "1"
    env["PLUGIN_SANDBOX"] = "1"
    return env


def _parse(stdout: str) -> dict:
    text = str(stdout or "")[-_MAX_OUTPUT:]
    for line in reversed(text.splitlines()):
        if line.startswith(_MARK):
            try:
                data = json.loads(line[len(_MARK):])
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}
    return {}


async def run(manifest: ToolManifest, args: dict, ctx: ToolContext) -> ToolResult:
    """在子进程执行 handler；超时会 kill，不会拖住主事件循环。"""
    if not enabled():
        raise RuntimeError("PLUGIN_ISOLATE=0")
    if not str(manifest.handler or "").strip():
        return ToolResult(status="failed", summary="sandbox 工具缺少 handler",
                          error="missing_handler")
    payload = {
        "handler": manifest.handler,
        "args": dict(args or {}),
        "ctx": {
            "session_id": ctx.session_id,
            "speaker_id": ctx.speaker_id,
            "chat_type": ctx.chat_type,
        },
    }
    timeout = max(0.2, float(manifest.timeout_ms or 8000) / 1000.0)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _CHILD,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(Path.cwd()),
        env=_clean_env(),
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
            timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        await proc.wait()
        return ToolResult(status="timeout", summary=f"{manifest.name} 子进程超时",
                          error=f"timeout>{manifest.timeout_ms}ms")
    data = _parse((out or b"").decode("utf-8", errors="ignore"))
    if not data:
        tail = (err or b"").decode("utf-8", errors="ignore")[-500:]
        return ToolResult(status="failed", summary=f"{manifest.name} 子进程无结果",
                          error=tail or "sandbox_no_output")
    return ToolResult(
        status=str(data.get("status") or "ok"),
        summary=str(data.get("summary") or "")[:2000],
        data=data.get("data") if isinstance(data.get("data"), dict) else {},
        artifact_id=str(data.get("artifact_id") or ""),
        evidence=[str(x) for x in (data.get("evidence") or [])],
        error=str(data.get("error") or ""),
        cost={"sandbox": 1},
    )


def probe(args: dict | None = None) -> dict:
    """自测用：返回 pid / cwd / 是否拿到敏感 env；不要在生产工具里用。"""
    import time
    args = args or {}
    time.sleep(max(0.0, float(args.get("sleep") or 0.0)))
    return {
        "status": "ok",
        "summary": "sandbox probe",
        "data": {
            "pid": os.getpid(),
            "cwd": os.getcwd(),
            "has_openai_key": bool(os.getenv("OPENAI_API_KEY")),
            "has_bot_token": bool(os.getenv("ONEBOT_ACCESS_TOKEN")),
            "sandbox": os.getenv("PLUGIN_SANDBOX", ""),
        },
    }
