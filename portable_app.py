"""Portable HTTP 入口（不依赖 NoneBot）。

启动：
  PORTABLE_PORT=8080 uvicorn portable_app:app --host 0.0.0.0 --port 8080

入站：
  POST /chat
  {
    "platform": "discord", "chat_type": "group", "native_id": "123",
    "message_id": "m1", "sender": {"id": "u1", "name": "A"},
    "text": "在吗"
  }

  WAITING_USER 后恢复：
  POST /chat 同一 payload，额外带 "decision_id": "d_xxx"，text 填回复。

出站：
  · 配了 CUSTOM_CHAT_WEBHOOK → POST 过去；
  · 没配 → 响应 JSON 里直接返回 text，方便本地联调。
"""
from __future__ import annotations

from fastapi import FastAPI

from services.adapters.custom_http import CustomHTTPAdapter
from services.portable import build_default

app = FastAPI(title="portable-agent-flow")
_bot = build_default()


@app.get("/healthz")
async def healthz():
    return {
        "ok": True,
        "tools": [s["function"]["name"] for s in _bot.tools()],
        "model": bool(__import__("os").getenv("PORTABLE_LLM_MODEL")
                      or __import__("os").getenv("OPENAI_MODEL")),
    }


@app.post("/chat")
async def chat(payload: dict):
    event = CustomHTTPAdapter.from_payload(payload or {})
    return await _bot.handle_event(
        event, decision_id=str((payload or {}).get("decision_id") or ""))
