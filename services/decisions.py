# services/decisions.py
"""WAITING_USER 的待决请求存储。

一次回复没有结束时，ReplySession 进入 WAITING_USER；
DecisionRequest 落盘，用户回复后用 decision_id 恢复同一轮。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .contracts import DecisionOption, DecisionRequest

PATH = Path(os.getenv("DECISION_STATE_FILE", "data/state/pending_decisions.json"))
_LOCK = threading.Lock()
logger = logging.getLogger(__name__)


class DecisionStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or PATH)
        self._items: dict[str, DecisionRequest] = {}
        self._load()

    def put(self, req: DecisionRequest) -> None:
        if not req.created_at:
            req.created_at = time.time()
        with _LOCK:
            self._items[req.decision_id] = req
            self._save()

    def get(self, decision_id: str) -> DecisionRequest | None:
        self.expire()
        return self._items.get(str(decision_id or ""))

    def pop(self, decision_id: str) -> DecisionRequest | None:
        with _LOCK:
            req = self._items.pop(str(decision_id or ""), None)
            self._save()
            return req

    def mark_prompt(self, decision_id: str, message_id: str) -> None:
        with _LOCK:
            req = self._items.get(str(decision_id or ""))
            if req is not None:
                req.prompt_message_id = str(message_id or "")
                self._save()

    def match(self, session_id: str, user_id: str = "",
              reply_to: str = "") -> DecisionRequest | None:
        """按 session / 用户 / 引用消息找 pending decision。"""
        self.expire()
        cands = [r for r in self._items.values() if r.session_id == session_id]
        if reply_to:
            hit = [r for r in cands if r.prompt_message_id == reply_to]
            if hit:
                cands = hit
        if user_id:
            cands = [r for r in cands
                     if not r.target_user_id or r.target_user_id == user_id]
            if not cands:
                return None
        if not cands:
            return None
        return max(cands, key=lambda r: r.created_at)

    def expire(self, now: float | None = None) -> int:
        t = time.time() if now is None else float(now)
        with _LOCK:
            old = [k for k, r in self._items.items()
                   if r.timeout_sec and t - r.created_at > r.timeout_sec]
            for k in old:
                self._items.pop(k, None)
            if old:
                self._save()
            return len(old)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        for row in (data.get("items") or []) if isinstance(data, dict) else []:
            try:
                opts = [DecisionOption(**o) for o in (row.get("options") or [])]
                self._items[row["decision_id"]] = DecisionRequest(
                    **{**row, "options": opts})
            except Exception:
                continue

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(
                {"items": [asdict(r) for r in self._items.values()]},
                ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except Exception as e:
            logger.warning(f"[DECISION] 落盘失败 {self.path}: "
                           f"{type(e).__name__}: {e}")


store = DecisionStore()
