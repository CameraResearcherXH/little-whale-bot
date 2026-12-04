# services/tooling/gateway.py
"""ToolManifest 的统一执行入口。

支持：
  · python: "module:func" 或 "pkg.module:func"
  · http:   POST endpoint
  · mcp:    预留，暂返回 failed

只负责执行和归一化，不做权限/索引/注册。
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
from typing import Any
from urllib.parse import urlparse

from ..contracts import ToolContext, ToolManifest, ToolResult


def _cfg(key: str, default: str = "") -> str:
    v = os.getenv(key)
    if v is not None and str(v).strip() != "":
        return str(v)
    try:
        import nonebot
        v = getattr(nonebot.get_driver().config, key.lower(), None)
        if v is not None and str(v).strip() != "":
            return str(v)
    except Exception:
        pass
    return default


async def execute(manifest: ToolManifest, args: dict, ctx: ToolContext) -> ToolResult:
    try:
        timeout = max(0.2, float(manifest.timeout_ms or 8000) / 1000.0)
        if manifest.kind == "http":
            return await asyncio.wait_for(_http(manifest, args, ctx), timeout=timeout)
        if manifest.kind == "mcp":
            return ToolResult(
                status="failed",
                summary=f"{manifest.name} 是 MCP 工具，当前进程未接 MCP",
                error="mcp_not_implemented",
            )
        if getattr(manifest, "sandbox", False):
            from .sandbox import enabled as _sandbox_enabled, run as _sandbox_run
            if _sandbox_enabled():
                return await asyncio.wait_for(
                    _sandbox_run(manifest, args, ctx), timeout=timeout + 1.0)
        return await asyncio.wait_for(_python(manifest, args, ctx), timeout=timeout)
    except asyncio.TimeoutError:
        return ToolResult(
            status="timeout",
            summary=f"{manifest.name} 超时",
            error=f"timeout>{manifest.timeout_ms}ms",
        )
    except Exception as e:
        return ToolResult(
            status="failed",
            summary=f"{manifest.name} 执行失败",
            error=f"{type(e).__name__}: {e}",
        )


async def _python(manifest: ToolManifest, args: dict, ctx: ToolContext) -> ToolResult:
    fn = _resolve(manifest.handler)
    if fn is None:
        return ToolResult(
            status="failed",
            summary=f"{manifest.name} 找不到 handler",
            error=f"handler not found: {manifest.handler}",
        )
    _set_legacy_ctx(ctx)
    if _wants_ctx(fn):
        result = fn(args, ctx)
    else:
        result = fn(args)
    if inspect.isawaitable(result):
        result = await result
    return normalize(result, manifest.name)


def _resolve(handler: str):
    h = str(handler or "").strip()
    if ":" not in h:
        return None
    mod_name, fn_name = h.split(":", 1)
    try:
        mod = importlib.import_module(mod_name)
        return getattr(mod, fn_name)
    except Exception:
        return None


def _wants_ctx(fn) -> bool:
    try:
        sig = inspect.signature(fn)
    except Exception:
        return False
    positional = [
        p for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                      inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL
           for p in sig.parameters.values()):
        return True
    return len(positional) >= 2


async def _http(manifest: ToolManifest, args: dict, ctx: ToolContext) -> ToolResult:
    try:
        import httpx
    except Exception as e:
        return ToolResult(
            status="failed",
            summary=f"{manifest.name} 缺少 httpx",
            error=f"{type(e).__name__}: {e}",
        )
    allow = {x.strip().lower() for x in
             _cfg("TOOL_HTTP_ALLOWLIST", "").split(",") if x.strip()}
    host = str(urlparse(str(manifest.endpoint or "")).hostname or "").lower()
    if not allow:
        return ToolResult(
            status="rejected",
            summary=f"{manifest.name} 的 HTTP 出口未配置白名单",
            error="http_allowlist_empty",
        )
    if not host or not any(
            host == x or host.endswith("." + x) for x in allow):
        return ToolResult(
            status="rejected",
            summary=f"{manifest.name} 的域名不在 TOOL_HTTP_ALLOWLIST：{host}",
            error="http_host_not_allowed",
        )
    payload = {
        "tool": manifest.name,
        "args": args,
        "context": {
            "session_id": ctx.session_id,
            "speaker_id": ctx.speaker_id,
            "speaker_name": ctx.speaker_name,
            "message_id": ctx.message_id,
            "chat_type": ctx.chat_type,
        },
    }
    async with httpx.AsyncClient(timeout=max(1.0, manifest.timeout_ms / 1000.0)) as c:
        r = await c.post(manifest.endpoint, json=payload)
        r.raise_for_status()
        try:
            data = r.json()
        except Exception:
            data = {"summary": r.text[:2000]}
    return normalize(data, manifest.name)


def _set_legacy_ctx(ctx: ToolContext) -> None:
    """把新 ToolContext 同步到旧 llm.TOOL_CTX。

    现有 30+ 个工具仍通过 TOOL_CTX 取 bot/event/speaker_qq；
    新 Gateway 不设置它，旧工具会拿不到上下文。
    """
    try:
        from .. import llm
        values = {
            "bot": ctx.extras.get("bot"),
            "event": ctx.extras.get("event"),
            "speaker_qq": ctx.speaker_id,
            "speaker_name": ctx.speaker_name,
            "turn_id": ctx.extras.get("turn_id", ""),
            "text": ctx.extras.get("text", ""),
            "addressed": ctx.extras.get("addressed", True),
        }
        clean = {k: v for k, v in values.items() if v is not None}
        if clean:
            llm.TOOL_CTX.update(clean)
    except Exception:
        pass


def normalize(result: Any, name: str = "") -> ToolResult:
    """把旧 handler 的返回值统一成 ToolResult，并做硬截断。"""
    from .limits import trim_result
    return trim_result(_normalize_raw(result, name))


def _normalize_raw(result: Any, name: str = "") -> ToolResult:
    """把旧 handler 的返回值统一成 ToolResult。"""
    if isinstance(result, ToolResult):
        return result
    if result is None:
        return ToolResult(status="empty", summary="")
    if isinstance(result, dict):
        if any(k in result for k in ("status", "summary", "data", "error")):
            return ToolResult(
                status=str(result.get("status") or "ok"),
                summary=str(result.get("summary") or "")[:2000],
                data=result.get("data") if isinstance(result.get("data"), dict) else {},
                artifact_id=str(result.get("artifact_id") or ""),
                evidence=[str(x) for x in (result.get("evidence") or [])],
                error=str(result.get("error") or ""),
                cost=result.get("cost") if isinstance(result.get("cost"), dict) else {},
            )
        return ToolResult(
            status="ok",
            summary=json.dumps(result, ensure_ascii=False)[:2000],
            data=result,
        )
    if isinstance(result, (list, tuple)):
        return ToolResult(
            status="ok",
            summary="；".join(str(x) for x in result)[:2000],
            data={"items": list(result)},
        )
    return ToolResult(status="ok", summary=str(result)[:2000])
