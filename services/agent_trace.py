"""子 agent 的输入/输出 trace（summary / intent / conv_state）。

主 LLM 已有 `data/llm_trace`，mood_judge 已有 `data/mood_judge_trace`；
这里补上另外三个“会争注意力”的 agent，默认关闭，AGENT_TRACE=1 开启。

输出：data/agent_trace/<stage>.jsonl，一行一个 JSON。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

_ENABLED = os.getenv("AGENT_TRACE", "0").strip().lower() in (
    "1", "true", "yes", "on")
_MAX_PROMPT = 20000


def enabled() -> bool:
    return _ENABLED


def dump(stage: str, session: str, model: str, prompt: str,
         output: str = "", *, ms: float = 0.0, extra: dict | None = None) -> None:
    if not _ENABLED:
        return
    try:
        p = Path("data/agent_trace") / (str(stage or "unknown") + ".jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "at": time.time(),
            "stage": str(stage or ""),
            "session": str(session or ""),
            "model": str(model or ""),
            "ms": round(float(ms or 0.0), 1),
            "prompt": str(prompt or "")[:_MAX_PROMPT],
            "output": str(output or "")[:_MAX_PROMPT],
        }
        if extra:
            row["extra"] = extra
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass
