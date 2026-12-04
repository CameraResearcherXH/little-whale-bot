# services/backends/local.py
"""本地全栈后端。

RAG 复用 services.local_rag；
子 agent 走本地 OpenAI 兼容端点（Ollama / vLLM / llama.cpp）。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict

from ..contracts import AgentResult, AgentTask


class LocalBackend:
    name = "local"
    kind = "local"

    def __init__(self) -> None:
        self.url = (
            os.getenv("LOCAL_AGENT_URL", "").strip()
            or os.getenv("LOCAL_LLM_URL", "").strip()
        )
        self.model = (
            os.getenv("LOCAL_AGENT_MODEL", "").strip()
            or os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b").strip()
        )
        self.timeout = float(os.getenv("LOCAL_AGENT_TIMEOUT", "2.5") or 2.5)

    async def health(self) -> bool:
        # 本地 RAG 永远可用；子 agent 没配 URL 时只影响 run_agent。
        return True

    async def run_agent(self, task: AgentTask) -> AgentResult:
        if not self.url:
            return AgentResult(
                task_id=task.task_id, agent=task.type, status="failed",
                summary="没配 LOCAL_AGENT_URL / LOCAL_LLM_URL",
                error="local_agent_not_configured")
        try:
            import httpx
        except Exception as e:
            return AgentResult(
                task_id=task.task_id, agent=task.type, status="failed",
                error=f"httpx unavailable: {type(e).__name__}: {e}")
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _system_prompt(task)},
                {"role": "user", "content": json.dumps(asdict(task), ensure_ascii=False)},
            ],
            "temperature": 0,
            "max_tokens": int((task.budget or {}).get("max_tokens") or 300),
        }
        url = _chat_url(self.url)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.post(url, json=payload)
                r.raise_for_status()
                body = r.json()
            content = (((body.get("choices") or [{}])[0]
                        .get("message") or {}).get("content") or "")
            return _parse_result(content, task)
        except Exception as e:
            return AgentResult(
                task_id=task.task_id, agent=task.type, status="failed",
                error=f"{type(e).__name__}: {e}")

    async def recall(self, query: str, **kwargs) -> dict:
        try:
            from .. import local_rag as _lr
            return await _lr.recall(
                str(query or ""),
                speaker_qq=str(kwargs.get("speaker_qq") or ""),
                gid=str(kwargs.get("gid") or ""),
            )
        except Exception as e:
            return {"facts": [], "events": [], "emotions": [],
                    "self_state": "", "source": "local_error",
                    "error": f"{type(e).__name__}: {e}"}

    async def library(self, query: str, **kwargs) -> dict:
        return await self.recall(query, **kwargs)


def _chat_url(url: str) -> str:
    u = str(url or "").rstrip("/")
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1"):
        return u + "/chat/completions"
    return u + "/v1/chat/completions"


def _system_prompt(task: AgentTask) -> str:
    return (
        f"你是子 agent「{task.type}」，不是聊天角色，不参与对话。\n"
        f"任务：{task.goal}\n"
        "只根据给定 context 回答；不猜、不补、不编；"
        "不写人格、不复述隐私、不输出用户可见文本。\n"
        "只输出 JSON，符合 schema；不要 markdown、不要解释。\n"
        "信息不足 -> status=empty；部分完成 -> status=partial。"
    )


def _parse_result(content: str, task: AgentTask) -> AgentResult:
    t = str(content or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        obj = json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        try:
            obj = json.loads(m.group(0)) if m else {}
        except Exception:
            obj = {}
    if not isinstance(obj, dict):
        return AgentResult(
            task_id=task.task_id, agent=task.type, status="failed",
            summary=str(content or "")[:200], error="bad_json")
    return AgentResult(
        task_id=str(obj.get("task_id") or task.task_id),
        agent=str(obj.get("agent") or task.type),
        version=str(obj.get("version") or "1"),
        status=str(obj.get("status") or "ok"),
        summary=str(obj.get("summary") or "")[:1200],
        data=obj.get("data") if isinstance(obj.get("data"), dict) else {},
        evidence=[str(x) for x in (obj.get("evidence") or [])],
        confidence=float(obj.get("confidence") or 0.0),
        error=str(obj.get("error") or ""),
        cost=obj.get("cost") if isinstance(obj.get("cost"), dict) else {},
    )
