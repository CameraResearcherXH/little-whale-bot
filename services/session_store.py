"""ReplySession 快照存储（WAITING_USER / 重启恢复用）。

只存 JSON 可序列化的快照，不存 bot/event/DB 连接。
默认目录：data/agent_flow/sessions。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

_SAFE = re.compile(r"[^0-9A-Za-z_.-]+")
logger = logging.getLogger(__name__)


class SessionStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.getenv("AGENT_SESSION_DIR",
                                          "data/agent_flow/sessions"))
        self._lock = threading.Lock()

    def _path(self, session_id: str) -> Path:
        name = _SAFE.sub("_", str(session_id or "unknown"))[:120]
        return self.root / (name + ".json")

    def save(self, session_id: str, data: dict) -> None:
        if not session_id or not isinstance(data, dict):
            return
        with self._lock:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                p = self._path(session_id)
                tmp = p.with_suffix(".json.tmp")
                payload = dict(data)
                payload["_saved_at"] = time.time()
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                               encoding="utf-8")
                tmp.replace(p)
            except Exception as e:
                logger.warning(f"[SESSION] 快照写入失败 {session_id}: "
                               f"{type(e).__name__}: {e}")

    def load(self, session_id: str) -> dict | None:
        try:
            p = self._path(session_id)
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def delete(self, session_id: str) -> None:
        with self._lock:
            try:
                self._path(session_id).unlink()
            except Exception as e:
                logger.warning(f"[SESSION] 快照删除失败 {session_id}: "
                               f"{type(e).__name__}: {e}")

    def by_decision(self, decision_id: str) -> tuple[str, dict] | None:
        """按 pending decision 找快照；不依赖内存索引，重启也能找。"""
        did = str(decision_id or "")
        if not did or not self.root.exists():
            return None
        for p in self.root.glob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            pending = data.get("pending_decision") or {}
            if str(pending.get("decision_id") or "") == did:
                sid = str(data.get("id") or p.stem)
                return sid, data
        return None

    def count(self) -> int:
        try:
            return len(list(self.root.glob("*.json")))
        except Exception:
            return 0
