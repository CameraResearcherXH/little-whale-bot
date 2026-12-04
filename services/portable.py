# services/portable.py
"""Portable 入口：不依赖 NoneBot 的最小 Agent Flow 运行时。

边界：
  · 入站：ChatEvent（CustomHTTP / 其他桥接层转好）
  · 编排：ReplySession（context / tool loop / WAITING_USER / close）
  · 工具：ToolRegistry（plugin.toml manifest）+ 内置 send
  · 出站：ChatAdapter.send
  · 模型：OpenAI 兼容 /chat/completions（PORTABLE_LLM_*）

状态边界：
  · portable 读 memory/mood/profiles 做上下文，但不跑 mood_judge/mood.observe，
    不会更新心情/好感；需要情感闭环请用 NoneBot 模式。
  · record=True 只记 lorebook/query，不写 memory_v2。

这个模块不 import nonebot；线上 NoneBot 仍走 plugins/chat。
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Awaitable, Callable

from .adapters.custom_http import CustomHTTPAdapter
from .contracts import (
    ChatEvent,
    DecisionRequest,
    DecisionResponse,
    OutgoingMessage,
    ToolContext,
    ToolResult,
)
from .reply_session import ReplySession
from .session_store import SessionStore
from .tooling.registry import ToolRegistry

MainCall = Callable[[list, list], Awaitable[dict]]
ToolCall = Callable[[str, dict, ToolContext], Awaitable[ToolResult]]
logger = logging.getLogger(__name__)


SEND_SPEC = {
    "type": "function",
    "function": {
        "name": "send",
        "description": "把最终内容发到当前会话。portable 入口由运行时发送。",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "image": {"type": "string"},
                "voice": {"type": "string"},
            },
            "required": [],
        },
    },
}


def _env(key: str, default: str = "") -> str:
    v = os.getenv(key)
    return str(v) if v is not None and str(v).strip() else default


def _session_id(event: ChatEvent) -> str:
    return str(event.session_id or "")


def _out_text(session_id: str, text: str, reply_to: str = "") -> OutgoingMessage:
    return OutgoingMessage(
        session_id=session_id,
        segments=[{"type": "text", "data": {"text": str(text or "")}}],
        reply_to=str(reply_to or ""),
    )


async def llm_chat(messages: list, tools: list) -> dict:
    """OpenAI 兼容调用；没有配置就明确报错，不假装成功。"""
    base = _env("PORTABLE_LLM_BASE_URL") or _env("OPENAI_BASE_URL")
    key = _env("PORTABLE_LLM_API_KEY") or _env("OPENAI_API_KEY")
    model = _env("PORTABLE_LLM_MODEL") or _env("OPENAI_MODEL")
    if not base or not model:
        raise RuntimeError(
            "portable 模型未配置：设置 PORTABLE_LLM_BASE_URL / "
            "PORTABLE_LLM_MODEL（或 OPENAI_BASE_URL / OPENAI_MODEL）")
    import httpx
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": float(_env("PORTABLE_LLM_TEMPERATURE", "0.7") or 0.7),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = base.rstrip("/") + "/chat/completions"
    async with httpx.AsyncClient(timeout=float(_env("PORTABLE_LLM_TIMEOUT", "60") or 60)) as c:
        r = await c.post(url, json=payload, headers=headers)
        r.raise_for_status()
        data = r.json()
    msg = ((data.get("choices") or [{}])[0].get("message") or {})
    return {
        "content": str(msg.get("content") or ""),
        "tool_calls": list(msg.get("tool_calls") or []),
        "reason": str(msg.get("reasoning_content") or msg.get("reasoning") or ""),
    }


class PortableBot:
    """可注入 main_call / tool_call 的最小运行时，方便离线联调。"""

    def __init__(
        self,
        *,
        adapter: Any | None = None,
        registry: ToolRegistry | None = None,
        main_call: MainCall | None = None,
        tool_call: ToolCall | None = None,
        persona: str = "",
        protocol: str = "",
        rules: str = "",
        session_store: SessionStore | None = None,
    ) -> None:
        self.adapter = adapter or CustomHTTPAdapter()
        self.registry = registry or ToolRegistry()
        self.main_call = main_call or llm_chat
        self.tool_call = tool_call or self._default_tool_call
        self.persona = persona
        self.protocol = protocol
        self.rules = rules
        self.store = session_store or SessionStore()
        self.sessions: dict[str, ReplySession] = {}
        self.decisions: dict[str, str] = {}

    def tools(self) -> list[dict]:
        return [SEND_SPEC] + self.registry.specs()

    async def _default_tool_call(self, name: str, args: dict,
                                 ctx: ToolContext) -> ToolResult:
        if name == "send":
            segs = []
            if args.get("text"):
                segs.append({"type": "text", "data": {"text": str(args["text"])}})
            if args.get("image"):
                segs.append({"type": "image", "data": {"file": str(args["image"])}})
            if args.get("voice"):
                segs.append({"type": "voice", "data": {"file": str(args["voice"])}})
            if not segs:
                return ToolResult(status="empty", summary="没有内容可发")
            await self.adapter.send(OutgoingMessage(
                session_id=ctx.session_id, segments=segs))
            return ToolResult(status="ok", summary="发出去了")
        return await self.registry.call(name, args, ctx)

    def _new_session(self, event: ChatEvent) -> ReplySession:
        sid = _session_id(event)
        persona_text = self.persona
        if not str(persona_text or "").strip():
            try:
                from .context import build_persona
                _pname, persona_text = build_persona(sid)
            except Exception as e:
                logger.warning(f"[PORTABLE] persona 加载失败 {sid}: "
                               f"{type(e).__name__}: {e}")
                persona_text = ""
        s = ReplySession(
            session_id=sid,
            chat_type=event.chat_type,
            target_qq=event.sender_id,
            target_name=event.sender_name,
            persona=persona_text,
            protocol=self.protocol,
            current_text=event.text,
            rules=self.rules,
            tools=self.tools(),
        )
        # 和 NoneBot 共用同一份记忆/心情/档案/风格，而不是 portable 另起一套。
        try:
            from .context import build_context
            for item in build_context(
                    session_key=sid, text=event.text,
                    speaker_qq=event.sender_id,
                    speaker_name=event.sender_name,
                    addressed=True):
                s.add_context(item)
        except Exception as e:
            logger.warning(f"[PORTABLE] build_context 失败 {sid}: "
                           f"{type(e).__name__}: {e}")
        s.tool_ctx = ToolContext(
            session_id=sid,
            speaker_id=event.sender_id,
            speaker_name=event.sender_name,
            message_id=event.message_id,
            chat_type=event.chat_type,
            adapter=self.adapter,
            extras={"event": event.raw, "text": event.text,
                    "turn_id": s.id, "addressed": True},
        )
        return s

    async def handle_event(self, event: ChatEvent, *,
                           decision_id: str = "") -> dict:
        """处理一条入站消息；返回 final / waiting_user。"""
        if decision_id:
            did = str(decision_id)
            sid = self.decisions.pop(did, "")
            s = self.sessions.get(sid or "")
            if s is None:
                # 进程重启后内存 session 没了：按 decision 找落盘快照。
                found = self.store.by_decision(did)
                if found:
                    sid, snap = found
                    try:
                        s = ReplySession.from_snapshot(snap)
                        self.sessions[s.id] = s
                    except Exception as e:
                        logger.warning(f"[PORTABLE] 快照恢复失败 {sid}: "
                                       f"{type(e).__name__}: {e}")
                        s = None
            if s is None:
                return {"status": "error", "error": "decision_not_found"}
            s.resume_decision(DecisionResponse(
                decision_id=did,
                session_id=s.session_id,
                user_id=event.sender_id,
                text=event.text,
                message_id=event.message_id,
                timestamp=time.time(),
            ))
        else:
            s = self._new_session(event)
            self.sessions[s.id] = s
            s.start()

        out = await s.run(self.main_call, self.tool_call)
        if out.get("status") == "waiting_user":
            req: DecisionRequest = out["decision"]
            self.decisions[req.decision_id] = s.id
            # WAITING_USER 先落盘：重启后 PortableBot 可按 decision 恢复同一轮。
            self.store.save(s.id, s.to_snapshot())
            prompt = req.question
            if req.options:
                prompt += "\n" + "\n".join(
                    f"{i}. {o.label}" for i, o in enumerate(req.options, 1))
            await self.adapter.send(_out_text(s.session_id, prompt))
            return {
                "status": "waiting_user",
                "reply_session_id": s.id,
                "decision": {
                    "decision_id": req.decision_id,
                    "question": req.question,
                    "options": [
                        {"id": o.id, "label": o.label,
                         "description": o.description}
                        for o in req.options
                    ],
                    "timeout_sec": req.timeout_sec,
                },
            }

        text = str(out.get("text") or "")
        self.sessions.pop(s.id, None)
        self.store.delete(s.id)
        for k, v in list(self.decisions.items()):
            if v == s.id:
                self.decisions.pop(k, None)
        if text:
            await self.adapter.send(_out_text(s.session_id, text,
                                              reply_to=event.message_id))
        return {
            "status": "final",
            "reply_session_id": s.id,
            "text": text,
            "style_used": s.style_used,
            "meme_used": s.meme_used,
        }


def build_default() -> PortableBot:
    """从 plugins/third 扫 manifest，构造默认 portable bot。"""
    r = ToolRegistry()
    r.load_dir("plugins/third")
    return PortableBot(registry=r)
