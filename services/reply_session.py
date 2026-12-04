# services/reply_session.py
"""一次回复的临时会话（Agent Flow v4）。

边界：
  · 一次回复 = 一个 ReplySession；
  · 新消息 = 新 ReplySession；
  · 需要用户决策时进入 WAITING_USER，不关闭；
  · 关闭时只留 ReplyOutcome，原始 tool 流水不进下一轮。

这个模块不 import nonebot；主链路可以继续用旧 llm.call_llm。
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .contracts import (
    AgentResult,
    ContextSlice,
    DecisionOption,
    DecisionRequest,
    DecisionResponse,
    ReplyOutcome,
    ToolContext,
    ToolResult,
)
from .context.meme import parse_meme_choice
from .context.style import parse_style_choice

MainCall = Callable[[list, list], Awaitable[dict]]
ToolCall = Callable[[str, dict, ToolContext], Awaitable[ToolResult]]


@dataclass
class ReplySession:
    session_id: str
    chat_type: str = "group"
    target_qq: str = ""
    target_name: str = ""
    persona: str = ""
    protocol: str = ""
    session_env: str = ""
    history: list[str] = field(default_factory=list)
    current_text: str = ""
    rules: str = ""
    tools: list[dict] = field(default_factory=list)
    tool_ctx: ToolContext | None = None

    id: str = field(default_factory=lambda: f"r_{uuid.uuid4().hex[:12]}")
    state: str = "OPEN"                 # OPEN/CONTEXT/PLAN/ACT/WAITING_USER/FINAL/CLOSED
    plan: dict = field(default_factory=dict)
    context: dict[str, ContextSlice] = field(default_factory=dict)
    messages: list[dict] = field(default_factory=list)
    tool_rounds: int = 0
    max_tool_rounds: int = 6
    artifacts: dict = field(default_factory=dict)
    tools_used: list[str] = field(default_factory=list)
    tool_evidence: list[str] = field(default_factory=list)
    pending_decision: DecisionRequest | None = None
    pending_call_id: str = ""
    style_used: str = ""
    meme_used: str = ""
    outcome: ReplyOutcome | None = None
    started_at: float = field(default_factory=time.time)

    # ---------- context ----------

    def add_context(self, item: ContextSlice | None) -> None:
        if item is None or not str(item.text or "").strip():
            return
        old = self.context.get(item.key)
        if old is None or item.priority >= old.priority:
            self.context[item.key] = item
        self.state = "CONTEXT"

    def context_text(self) -> str:
        items = sorted(self.context.values(), key=lambda x: (x.priority, x.key))
        return "\n\n".join(x.text for x in items if x.text).strip()

    def build_messages(self) -> list[dict]:
        msgs: list[dict] = []
        if self.persona:
            msgs.append({"role": "system", "content": self.persona})
        if self.protocol:
            msgs.append({"role": "system", "content": self.protocol})
        if self.session_env:
            msgs.append({"role": "system", "content": self.session_env})
        ctx = self.context_text()
        if ctx:
            msgs.append({"role": "system", "content": ctx})
        if self.history:
            msgs.append({"role": "system", "content": "▍历史\n" + "\n".join(self.history)})
        if self.rules:
            msgs.append({"role": "system", "content": self.rules})
        if self.current_text:
            msgs.append({"role": "user", "content": self.current_text})
        return msgs

    def start(self) -> list[dict]:
        self.messages = self.build_messages()
        self.state = "PLAN"
        return self.messages

    # ---------- tool loop ----------

    def append_assistant_tool_calls(self, calls: list[dict]) -> None:
        self.messages.append({"role": "assistant", "content": "", "tool_calls": calls})
        self.state = "ACT"

    def append_tool_result(self, call_id: str, name: str, result: ToolResult) -> None:
        from .tooling.limits import trim_result
        result = trim_result(result)
        self.messages.append({
            "role": "tool",
            "tool_call_id": str(call_id),
            "name": str(name),
            "content": json.dumps({
                "status": result.status,
                "summary": result.summary,
                "data": result.data,
                "artifact_id": result.artifact_id,
                "evidence": result.evidence,
                "error": result.error,
            }, ensure_ascii=False),
        })
        if result.artifact_id:
            self.artifacts[result.artifact_id] = result
        if name:
            self.tools_used.append(str(name))
        if result.evidence:
            self.tool_evidence.extend(str(x) for x in result.evidence)
            self.tool_evidence = self.tool_evidence[-30:]
        self.state = "ACT"

    # ---------- WAITING_USER ----------

    def wait_user(self, request: DecisionRequest, call_id: str = "") -> None:
        self.pending_decision = request
        self.pending_call_id = str(call_id or request.decision_id)
        self.state = "WAITING_USER"

    def resume_decision(self, resp: DecisionResponse) -> None:
        if self.pending_decision is None:
            return
        data = {
            "status": "ok",
            "summary": f"用户选择：{resp.selected or resp.text or '无'}",
            "data": {
                "selected": resp.selected,
                "text": resp.text,
                "user_id": resp.user_id,
            },
            "artifact_id": "",
            "evidence": [],
            "error": "",
        }
        self.messages.append({
            "role": "tool",
            "tool_call_id": self.pending_call_id,
            "name": "ask_user",
            "content": json.dumps(data, ensure_ascii=False),
        })
        self.pending_decision = None
        self.pending_call_id = ""
        self.state = "ACT"

    @staticmethod
    def decision_from_args(args: dict, *, session_id: str, reply_session_id: str,
                           target_user_id: str = "") -> DecisionRequest:
        opts = []
        for i, x in enumerate(args.get("options") or [], 1):
            if isinstance(x, dict):
                opts.append(DecisionOption(
                    id=str(x.get("id") or f"o{i}"),
                    label=str(x.get("label") or x.get("text") or f"选项{i}"),
                    description=str(x.get("description") or ""),
                ))
            else:
                opts.append(DecisionOption(id=f"o{i}", label=str(x)))
        return DecisionRequest(
            decision_id=f"d_{uuid.uuid4().hex[:10]}",
            session_id=session_id,
            reply_session_id=reply_session_id,
            question=str(args.get("question") or "需要你确认一下"),
            kind=str(args.get("kind") or "choice"),
            target_user_id=str(target_user_id or ""),
            options=opts,
            allow_free_text=bool(args.get("allow_free_text", True)),
            default=str(args.get("default") or ""),
            timeout_sec=float(args.get("timeout_sec") or 120),
            context_summary=str(args.get("context_summary") or "")[:300],
            created_at=time.time(),
        )

    # ---------- final ----------

    def finalize(self, text: str) -> str:
        clean, style = parse_style_choice(text)
        clean, meme = parse_meme_choice(clean)
        self.style_used = style
        self.meme_used = str((meme or {}).get("title") or "")
        self.state = "FINAL"
        return clean.strip()

    def close(self, final_text: str = "", think: str = "", intent: str = "",
              cost: dict | None = None) -> ReplyOutcome:
        self.outcome = ReplyOutcome(
            session_id=self.session_id,
            reply_session_id=self.id,
            target_qq=self.target_qq,
            target_name=self.target_name,
            intent=intent,
            tools_used=list(self.tools_used),
            evidence=list(self.tool_evidence),
            style_used=self.style_used,
            meme_used=self.meme_used,
            final_text=final_text,
            think=think,
            cost=cost or {},
        )
        self.state = "CLOSED"
        return self.outcome

    # ---------- snapshot ----------

    def to_snapshot(self) -> dict:
        """JSON 快照；只留恢复同一轮所需的状态，不落 bot/event。"""
        from dataclasses import asdict
        ctx = None
        if self.tool_ctx is not None:
            ctx = {
                "session_id": self.tool_ctx.session_id,
                "speaker_id": self.tool_ctx.speaker_id,
                "speaker_name": self.tool_ctx.speaker_name,
                "message_id": self.tool_ctx.message_id,
                "chat_type": self.tool_ctx.chat_type,
                "extras": {
                    k: v for k, v in (self.tool_ctx.extras or {}).items()
                    if k in ("text", "turn_id", "addressed")
                },
            }
        return {
            "version": 1,
            "id": self.id,
            "session_id": self.session_id,
            "chat_type": self.chat_type,
            "target_qq": self.target_qq,
            "target_name": self.target_name,
            "persona": self.persona,
            "protocol": self.protocol,
            "session_env": self.session_env,
            "history": list(self.history),
            "current_text": self.current_text,
            "rules": self.rules,
            "tools": list(self.tools),
            "state": self.state,
            "plan": dict(self.plan),
            "context": {k: asdict(v) for k, v in self.context.items()},
            "messages": list(self.messages),
            "tool_rounds": self.tool_rounds,
            "max_tool_rounds": self.max_tool_rounds,
            "tools_used": list(self.tools_used),
            "tool_evidence": list(self.tool_evidence),
            "pending_decision": (asdict(self.pending_decision)
                                 if self.pending_decision is not None else None),
            "pending_call_id": self.pending_call_id,
            "style_used": self.style_used,
            "meme_used": self.meme_used,
            "started_at": self.started_at,
            "tool_ctx": ctx,
        }

    @classmethod
    def from_snapshot(cls, data: dict) -> "ReplySession":
        from dataclasses import fields
        from .contracts import ContextSlice, DecisionOption
        if not isinstance(data, dict):
            raise ValueError("snapshot 不是 dict")
        kwargs = dict(
            session_id=str(data.get("session_id") or ""),
            chat_type=str(data.get("chat_type") or "group"),
            target_qq=str(data.get("target_qq") or ""),
            target_name=str(data.get("target_name") or ""),
            persona=str(data.get("persona") or ""),
            protocol=str(data.get("protocol") or ""),
            session_env=str(data.get("session_env") or ""),
            history=[str(x) for x in (data.get("history") or [])],
            current_text=str(data.get("current_text") or ""),
            rules=str(data.get("rules") or ""),
            tools=list(data.get("tools") or []),
        )
        if str(data.get("id") or "").strip():
            kwargs["id"] = str(data["id"])
        s = cls(**kwargs)
        s.state = str(data.get("state") or "OPEN")
        s.plan = dict(data.get("plan") or {})
        s.messages = list(data.get("messages") or [])
        s.tool_rounds = int(data.get("tool_rounds") or 0)
        s.max_tool_rounds = int(data.get("max_tool_rounds") or 6)
        s.tools_used = [str(x) for x in (data.get("tools_used") or [])]
        s.tool_evidence = [str(x) for x in (data.get("tool_evidence") or [])]
        s.pending_call_id = str(data.get("pending_call_id") or "")
        s.style_used = str(data.get("style_used") or "")
        s.meme_used = str(data.get("meme_used") or "")
        s.started_at = float(data.get("started_at") or time.time())
        for k, v in (data.get("context") or {}).items():
            try:
                allowed = {f.name for f in fields(ContextSlice)}
                s.context[str(k)] = ContextSlice(
                    **{kk: vv for kk, vv in (v or {}).items() if kk in allowed})
            except Exception:
                continue
        pd = data.get("pending_decision")
        if isinstance(pd, dict):
            try:
                opts = [DecisionOption(**o) for o in (pd.get("options") or [])]
                allowed = {f.name for f in fields(DecisionRequest)}
                s.pending_decision = DecisionRequest(
                    **{k: v for k, v in pd.items()
                       if k in allowed and k != "options"}, options=opts)
            except Exception:
                s.pending_decision = None
        tc = data.get("tool_ctx")
        if isinstance(tc, dict):
            s.tool_ctx = ToolContext(
                session_id=str(tc.get("session_id") or s.session_id),
                speaker_id=str(tc.get("speaker_id") or ""),
                speaker_name=str(tc.get("speaker_name") or ""),
                message_id=str(tc.get("message_id") or ""),
                chat_type=str(tc.get("chat_type") or s.chat_type),
                extras=dict(tc.get("extras") or {}),
            )
        return s

    # ---------- generic run ----------

    async def run(self, call_main: MainCall, call_tool: ToolCall) -> dict:
        """最小可用的 agent loop；真实主链路可继续用旧 call_llm。

        返回：
          {"status":"final","text":...,"outcome":...}
          {"status":"waiting_user","decision":...}
        """
        if not self.messages:
            self.start()
        while self.tool_rounds < self.max_tool_rounds:
            resp = await call_main(self.messages, self.tools)
            calls = list((resp or {}).get("tool_calls") or [])
            if not calls:
                text = str((resp or {}).get("content") or "")
                clean = self.finalize(text)
                outcome = self.close(clean, think=str((resp or {}).get("think") or ""))
                return {"status": "final", "text": clean, "outcome": outcome}

            self.append_assistant_tool_calls(calls)
            for c in calls:
                fn = c.get("function") or {}
                name = str(fn.get("name") or c.get("name") or "")
                try:
                    args = json.loads(fn.get("arguments") or c.get("arguments") or "{}")
                except Exception:
                    args = {}
                if name == "ask_user":
                    req = self.decision_from_args(
                        args,
                        session_id=self.session_id,
                        reply_session_id=self.id,
                        target_user_id=(self.tool_ctx.speaker_id if self.tool_ctx else ""),
                    )
                    self.wait_user(req, call_id=str(c.get("id") or ""))
                    return {"status": "waiting_user", "decision": req}
                result = await call_tool(name, args, self.tool_ctx or ToolContext(
                    session_id=self.session_id, chat_type=self.chat_type))
                self.append_tool_result(str(c.get("id") or ""), name, result)
            self.tool_rounds += 1
        # 轮数用完，强制收尾
        clean = self.finalize("（想了一会儿，还是不知道说啥好）")
        outcome = self.close(clean)
        return {"status": "final", "text": clean, "outcome": outcome}
