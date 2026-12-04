# services/backends/node.py
"""算力机 / node 后端。

现有能力继续复用 agent_client（RAG/图书馆）；
子 agent 走 node 的 `/api/agent/run`（新端点，未部署时明确 failed，不静默）。
"""
from __future__ import annotations

import os
from dataclasses import asdict

from ..contracts import AgentResult, AgentTask


class NodeBackend:
    name = "node"
    kind = "node"

    def __init__(self, base_url: str = "") -> None:
        self.base_url = (base_url or os.getenv("AGENT_BASE_URL", "http://127.0.0.1:8001")).rstrip("/")
        self.timeout = float(os.getenv("AGENT_TIMEOUT", "8.5") or 8.5)

    async def health(self) -> bool:
        try:
            import httpx
        except Exception:
            return False
        try:
            async with httpx.AsyncClient(timeout=1.5) as c:
                r = await c.get(f"{self.base_url}/api/heartbeat")
                return r.status_code == 200
        except Exception:
            return False

    async def run_agent(self, task: AgentTask) -> AgentResult:
        try:
            import httpx
        except Exception as e:
            return AgentResult(
                task_id=task.task_id, agent=task.type, status="failed",
                error=f"httpx unavailable: {type(e).__name__}: {e}")
        url = f"{self.base_url}/api/agent/run"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as c:
                r = await c.post(url, json=asdict(task))
                if r.status_code == 404:
                    return AgentResult(
                        task_id=task.task_id, agent=task.type, status="failed",
                        summary="node 还没有 /api/agent/run",
                        error="endpoint_missing")
                r.raise_for_status()
                data = r.json()
            return _to_result(data, task)
        except Exception as e:
            return AgentResult(
                task_id=task.task_id, agent=task.type, status="failed",
                error=f"{type(e).__name__}: {e}")

    async def recall(self, query: str, **kwargs) -> dict:
        try:
            from .. import agent_client as _ac
            return await _ac.recall(
                str(query or ""),
                speaker_qq=str(kwargs.get("speaker_qq") or ""),
                gid=str(kwargs.get("gid") or ""),
                timeout=kwargs.get("timeout"),
            )
        except Exception as e:
            return {"facts": [], "events": [], "emotions": [],
                    "self_state": "", "source": "node_error",
                    "error": f"{type(e).__name__}: {e}"}

    async def library(self, query: str, **kwargs) -> dict:
        return await self.recall(query, **kwargs)


def _to_result(data: dict, task: AgentTask) -> AgentResult:
    if not isinstance(data, dict):
        return AgentResult(task_id=task.task_id, agent=task.type,
                           status="failed", error="bad_json")
    # 兼容 {"result": {...}} / {"data": {...}}
    inner = data.get("result") if isinstance(data.get("result"), dict) else data
    return AgentResult(
        task_id=str(inner.get("task_id") or task.task_id),
        agent=str(inner.get("agent") or task.type),
        version=str(inner.get("version") or "1"),
        status=str(inner.get("status") or "ok"),
        summary=str(inner.get("summary") or ""),
        data=inner.get("data") if isinstance(inner.get("data"), dict) else {},
        evidence=[str(x) for x in (inner.get("evidence") or [])],
        confidence=float(inner.get("confidence") or 0.0),
        error=str(inner.get("error") or ""),
        cost=inner.get("cost") if isinstance(inner.get("cost"), dict) else {},
    )
