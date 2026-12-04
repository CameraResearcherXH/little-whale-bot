# services/ask_user.py
"""ask_user：发一个问题，停住同一轮，等用户回复后继续。

工作方式：
  1. 模型调 ask_user(question, options...)
  2. 这里用 bot.send 把问题发到当前会话
  3. 当前 tool loop 挂在这个 coroutine 上，不结束这一轮
  4. 用户下一条消息由 early_observe 捕获，匹配 pending decision
  5. Future 放行，ask_user 把用户回复作为 tool 结果还给模型
  6. 模型继续生成最终回复

注意：
  · 不阻塞事件循环，只挂起当前 session worker；
  · 超时后自动放弃，不编造答案；
  · 群聊只接受 target_user_id 本人的回复；
  · 重启后 pending decision 没有 Future，会被当成普通消息放走。
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import asdict
from typing import Any

from .contracts import DecisionOption, DecisionRequest, DecisionResponse
from .decisions import DecisionStore, store as default_store

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 500
MAX_TIMEOUT_SEC = 300.0
MIN_TIMEOUT_SEC = 15.0
_CONSUMED_MAX = 200


def _session_id(event: Any) -> str:
    gid = str(getattr(event, "group_id", "") or "")
    if gid:
        return f"group_{gid}"
    uid = str(getattr(event, "user_id", "") or "")
    return f"private_{uid}"


def _user_id(event: Any) -> str:
    return str(getattr(event, "user_id", "") or "")


def _message_id(event: Any) -> str:
    return str(getattr(event, "message_id", "") or "")


def _plain_text(event: Any) -> str:
    try:
        t = event.get_plaintext()
        if t:
            return str(t).strip()
    except Exception:
        pass
    try:
        return str(event.get_message()).strip()
    except Exception:
        return ""


def _reply_to(event: Any) -> str:
    reply = getattr(event, "reply", None)
    return str(getattr(reply, "message_id", "") or "")


def _option_list(raw: Any) -> list[DecisionOption]:
    if isinstance(raw, str):
        raw = [raw]
    out: list[DecisionOption] = []
    for i, x in enumerate(raw or [], 1):
        if isinstance(x, DecisionOption):
            out.append(x)
        elif isinstance(x, dict):
            out.append(DecisionOption(
                id=str(x.get("id") or f"o{i}"),
                label=str(x.get("label") or x.get("text") or f"选项{i}"),
                description=str(x.get("description") or ""),
            ))
        else:
            out.append(DecisionOption(id=f"o{i}", label=str(x)))
    return out


def _prompt_text(question: str, options: list[DecisionOption]) -> str:
    lines = [question]
    if options:
        lines.append("可选：")
        for i, o in enumerate(options, 1):
            tail = f"（{o.description}）" if o.description else ""
            lines.append(f"{i}. {o.label}{tail}")
        lines.append("回序号或直接说都行。")
    return "\n".join(lines)


def _save_wait_snapshot(session: Any, req: DecisionRequest) -> None:
    """WAITING_USER 落一份最小快照；NoneBot 主链路重启后靠它恢复上下文。"""
    try:
        from .session_store import SessionStore
        data = {}
        if session is not None:
            try:
                data = session.to_snapshot()
            except Exception:
                data = {}
        data.update({
            "id": req.reply_session_id or str(data.get("id") or ""),
            "session_id": req.session_id,
            "state": "WAITING_USER",
            "pending_decision": asdict(req),
            "pending_call_id": req.decision_id,
        })
        SessionStore().save(str(data.get("id") or req.reply_session_id), data)
    except Exception as e:
        logger.debug(f"[ASK] 快照失败: {type(e).__name__}: {e}")


def _drop_wait_snapshot(reply_session_id: str) -> None:
    try:
        from .session_store import SessionStore
        SessionStore().delete(str(reply_session_id or ""))
    except Exception:
        pass


def _decorate_prompt(event: Any, uid: str, prompt: str) -> Any:
    """群聊里 @ 一下被问的人，别让问题淹没在刷屏里。"""
    if not str(getattr(event, "group_id", "") or "") or not uid:
        return prompt
    try:
        from nonebot.adapters.onebot.v11 import MessageSegment
        return MessageSegment.at(str(uid)) + " " + prompt
    except Exception:
        return f"@{uid} {prompt}"


class AskUserManager:
    def __init__(self, store: DecisionStore | None = None) -> None:
        self.store = store or default_store
        self.pending: dict[str, asyncio.Future] = {}
        self.consumed: set[str] = set()

    async def ask(
        self,
        *,
        question: str,
        options: list[DecisionOption] | None = None,
        timeout_sec: float = 120.0,
        kind: str = "input",
        target_user_id: str = "",
        context_summary: str = "",
        bot: Any = None,
        event: Any = None,
        session_id: str = "",
        reply_session_id: str = "",
        session: Any = None,
    ) -> str:
        question = str(question or "").strip()[:MAX_QUESTION_CHARS]
        if not question:
            return "ask_user 没问成：问题为空。"
        if bot is None or event is None:
            return "ask_user 没问成：当前没有 bot/event，发不出去。"
        opts = _option_list(options)
        sid = str(session_id or _session_id(event))
        uid = str(target_user_id or _user_id(event))
        try:
            timeout = float(timeout_sec or 120.0)
        except Exception:
            timeout = 120.0
        timeout = max(MIN_TIMEOUT_SEC, min(MAX_TIMEOUT_SEC, timeout))
        req = DecisionRequest(
            decision_id=f"d_{uuid.uuid4().hex[:10]}",
            session_id=sid,
            reply_session_id=str(reply_session_id or f"r_{uuid.uuid4().hex[:10]}"),
            question=question,
            kind=str(kind or "input"),
            target_user_id=uid,
            options=opts,
            allow_free_text=True,
            timeout_sec=timeout,
            context_summary=str(context_summary or "")[:300],
            resume_token=f"ask_{uuid.uuid4().hex[:8]}",
            created_at=time.time(),
        )
        self.store.put(req)
        _save_wait_snapshot(session, req)

        try:
            sent = await bot.send(
                event, _decorate_prompt(event, uid, _prompt_text(question, opts)))
            mid = str(getattr(sent, "message_id", "") or "")
            if not mid and isinstance(sent, dict):
                mid = str(sent.get("message_id") or "")
            if mid:
                self.store.mark_prompt(req.decision_id, mid)
        except Exception as e:
            self.store.pop(req.decision_id)
            _drop_wait_snapshot(req.reply_session_id)
            logger.warning(f"[ASK] 发送失败 {sid}: {type(e).__name__}: {e}")
            return f"ask_user 没问成：消息发送失败（{type(e).__name__}）。别编答案。"

        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[req.decision_id] = fut
        logger.info(f"[ASK] {sid} 等 {uid or '当前用户'} 回复：{question[:40]}")
        try:
            resp: DecisionResponse = await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self.store.pop(req.decision_id)
            _drop_wait_snapshot(req.reply_session_id)
            logger.info(f"[ASK] {sid} 超时 {timeout:.0f}s → 放弃")
            return (f"用户在 {timeout:.0f} 秒内没有回复。不要编造答案；"
                    f"可以先用默认值，或者直接说没等到。")
        except asyncio.CancelledError:
            self.store.pop(req.decision_id)
            _drop_wait_snapshot(req.reply_session_id)
            raise
        finally:
            self.pending.pop(req.decision_id, None)

        _drop_wait_snapshot(req.reply_session_id)
        answer = str(resp.selected or resp.text or "").strip()
        logger.info(f"[ASK] {sid} 收到回复：{answer[:40]}")
        return f"用户回复：{answer}" if answer else "用户回复了，但内容是空的。"

    async def handle_event(self, bot: Any, event: Any) -> bool:
        """在 early_observe 里调用；命中 pending decision 就消费这条消息。"""
        mid = _message_id(event)
        if mid and mid in self.consumed:
            return True
        sid = _session_id(event)
        uid = _user_id(event)
        req = self.store.match(sid, uid, _reply_to(event))
        if req is None:
            return False
        fut = self.pending.get(req.decision_id)
        if fut is None or fut.done():
            # 进程重启 / 已超时：有快照就把「上一轮问过什么 + 用户回答」
            # 交给普通聊天轮继续；没有快照才当普通消息放走。
            text = _plain_text(event)
            try:
                from .session_store import SessionStore
                found = SessionStore().by_decision(req.decision_id)
            except Exception:
                found = None
            if found and text:
                try:
                    setattr(event, "_ask_resume", {
                        "question": req.question,
                        "answer": text,
                        "session_id": req.session_id,
                        "reply_session_id": req.reply_session_id,
                    })
                except Exception:
                    pass
                self.store.pop(req.decision_id)
                _drop_wait_snapshot(req.reply_session_id)
                logger.info(f"[ASK] {sid} 重启后恢复快照 → 交给普通聊天轮继续")
                return False
            self.store.pop(req.decision_id)
            return False
        text = _plain_text(event)
        if not text:
            return False

        selected = ""
        if req.options:
            for i, o in enumerate(req.options, 1):
                if text == str(i) or text == o.id or text == o.label:
                    selected = o.id
                    break
                if o.label and o.label in text:
                    selected = o.id
                    break

        resp = DecisionResponse(
            decision_id=req.decision_id,
            session_id=req.session_id,
            user_id=uid,
            selected=selected,
            text=text,
            message_id=mid,
            timestamp=time.time(),
        )
        if not fut.done():
            fut.set_result(resp)
        self.store.pop(req.decision_id)
        self._mark_consumed(mid)
        try:
            setattr(event, "_ask_user_consumed", True)
        except Exception:
            pass
        logger.info(f"[ASK] {sid} 命中 decision {req.decision_id} → 继续同一轮")
        return True

    def _mark_consumed(self, mid: str) -> None:
        if not mid:
            return
        self.consumed.add(mid)
        if len(self.consumed) > _CONSUMED_MAX:
            for x in list(self.consumed)[:50]:
                self.consumed.discard(x)

    def is_consumed(self, event: Any) -> bool:
        return bool(
            getattr(event, "_ask_user_consumed", False)
            or (_message_id(event) and _message_id(event) in self.consumed)
        )


manager = AskUserManager()


async def handle_event(bot: Any, event: Any) -> bool:
    return await manager.handle_event(bot, event)


def is_consumed(event: Any) -> bool:
    return manager.is_consumed(event)


def _ctx() -> dict:
    try:
        from . import llm
        return llm.TOOL_CTX
    except Exception:
        return {}


async def tool_ask_user(args: dict) -> str:
    """LLM 工具入口。"""
    ctx = _ctx()
    bot = ctx.get("bot")
    event = ctx.get("event")
    if bot is None or event is None:
        return "ask_user 没问成：当前没有 bot/event。"
    if ctx.get("_ask_user_used"):
        return "这一轮已经问过用户一次了，别再追问；先按已有信息回复。"
    ctx["_ask_user_used"] = True
    try:
        timeout = float((args or {}).get("timeout_sec") or 120.0)
    except Exception:
        timeout = 120.0
    session = None
    try:
        from . import llm as _llm
        session = _llm._REPLY_SESSION.get()
    except Exception:
        session = None
    return await manager.ask(
        question=str((args or {}).get("question") or ""),
        options=_option_list((args or {}).get("options")),
        timeout_sec=timeout,
        kind=str((args or {}).get("kind") or "input"),
        target_user_id=str((args or {}).get("target_qq") or _user_id(event)),
        context_summary=str((args or {}).get("context_summary")
                            or ctx.get("text") or ""),
        bot=bot,
        event=event,
        session_id=_session_id(event),
        reply_session_id=str(ctx.get("turn_id") or ""),
        session=session,
    )


ASK_USER_SPEC = {
    "type": "function",
    "function": {
        "name": "ask_user",
        "description": (
            "需要用户确认 / 补充关键信息时，发一个问题并停在这一轮等回复。"
            "什么时候用：要不要发、选哪个方案、缺一个只有用户知道的信息。"
            "什么时候不用：能自己判断、能从上下文查到、只是客气寒暄。"
            "一次只问一个问题；问题要短；用户回复后你会继续同一轮，不要重新开始。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "要问用户的一句话，尽量不超过 80 字",
                },
                "options": {
                    "type": "array",
                    "description": "可选：给用户几个选项",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "label": {"type": "string"},
                            "description": {"type": "string"},
                        },
                        "required": ["label"],
                    },
                },
                "kind": {
                    "type": "string",
                    "enum": ["input", "choice", "confirm", "approval"],
                    "description": "问题类型，默认 input",
                },
                "target_qq": {
                    "type": "string",
                    "description": "问谁；省略=当前说话人",
                },
                "timeout_sec": {
                    "type": "number",
                    "description": "等多久（秒），默认 120，最大 300",
                },
                "context_summary": {
                    "type": "string",
                    "description": "可选：这个问题在等什么",
                },
            },
            "required": ["question"],
        },
    },
}
