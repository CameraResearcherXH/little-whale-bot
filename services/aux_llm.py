# services/aux_llm.py
"""辅助小模型统一入口：本地 Ollama → API 兜底。

2026-12-08 用户：「可能是 node 没开。我们可以写一套降级逻辑。
                  是否可以用 api 的 deepseek 兜底？」

现状：`LOCAL_LLM_URL=http://127.0.0.1:11434/v1` 在容器里是 connection refused
（节点没起）。所有「辅助小模型」的活儿（八股打分、归类、短摘要）以前都是**直连
本地地址**，节点一挂就整条静默失效 —— 而且日志里只有一句 debug，看不出来。

这里统一成一条链：
    providers.chain(role)  =  [local, api…]
本地连不上 → 立刻换 API（`<ROLE>_FALLBACK=deepseek` 之类）；
API 也没有/也挂了 → 返回 ""，调用方按「没拿到」处理（绝不抛）。

配套：
    · 熔断 60 秒，避免每轮都白等一次 connect timeout；
    · 只记 WARN 一次（同一 provider 冷却期内不重复刷日志）；
    · `stats_text()` 给 /测函数 看当前链路和熔断状态。
"""
from __future__ import annotations

import os
import time

from nonebot import logger

COOLDOWN = float(os.getenv("AUX_COOLDOWN", "60") or 60)
DEFAULT_TIMEOUT = float(os.getenv("AUX_TIMEOUT", "20") or 20)

_DEAD: dict[str, float] = {}
STATS = {"ok": 0, "fail": 0, "by": {}}
# 上一次真正出结果的是谁（给 bagu_guard 之类回显「到底哪个模型打的分」）
LAST: dict[str, str] = {}


def _dead(name: str) -> bool:
    return _DEAD.get(name, 0) > time.time()


def alive(role: str = "aux") -> bool:
    """链上还有没有能用的 provider（给「要不要走规则兜底」判断用）。"""
    try:
        from . import providers
        return any(not _dead(p["provider"]) for p in providers.chain(role))
    except Exception:
        return False


async def chat(prompt: str, *, system: str = "", role: str = "aux",
               max_tokens: int = 220, temperature: float = 0.0,
               timeout: float = 0.0, session: str = "") -> str:
    """按降级链要一段补全文本；全挂返回 ""。"""
    text = str(prompt or "").strip()
    if not text:
        return ""
    try:
        from . import providers
        chain = providers.chain(role)
    except Exception as e:
        logger.debug(f"[AUX] 取链失败: {type(e).__name__}: {e}")
        return ""
    if not chain:
        return ""

    msgs = []
    if system:
        msgs.append({"role": "system", "content": str(system)})
    msgs.append({"role": "user", "content": text})

    for p in chain:
        name = str(p.get("provider") or "")
        if not name or _dead(name):
            continue
        url = str(p.get("base_url") or "").rstrip("/") + "/chat/completions"
        payload = {
            "model": p.get("model") or "",
            "messages": msgs,
            "temperature": float(temperature),
            str(p.get("max_tokens_field") or "max_tokens"): int(max_tokens),
        }
        headers = {"Content-Type": "application/json"}
        if p.get("api_key"):
            headers["Authorization"] = f"Bearer {p['api_key']}"
        t0 = time.monotonic()
        try:
            import httpx
            async with httpx.AsyncClient(
                    timeout=httpx.Timeout(timeout or DEFAULT_TIMEOUT, connect=3.0),
                    trust_env=False) as c:
                r = await c.post(url, json=payload, headers=headers)
                r.raise_for_status()
                data = r.json()
            raw = str(((((data or {}).get("choices") or [{}])[0]
                        .get("message") or {}).get("content")) or "")
            if not raw.strip():
                raise ValueError("空回复")
            STATS["ok"] += 1
            STATS["by"][name] = int(STATS["by"].get(name) or 0) + 1
            LAST[role] = f"{name}/{p.get('model')}"
            try:
                from . import llm_usage
                llm_usage.record_from_response(
                    data, purpose=role, provider=name,
                    model=str(p.get("model") or ""), session=str(session or ""))
            except Exception:
                pass
            logger.debug(f"[AUX] {role} ← {name}/{p.get('model')} "
                         f"{round((time.monotonic() - t0) * 1000)}ms")
            return raw.strip()
        except Exception as e:
            _DEAD[name] = time.time() + COOLDOWN
            logger.info(f"[AUX] {role}: {name} 不可用（{COOLDOWN:.0f}s 内跳过）"
                        f"：{type(e).__name__}: {str(e)[:90]}")
            continue

    STATS["fail"] += 1
    return ""


def last(role: str = "aux") -> str:
    """上一次实际出结果的 `provider/model`（没调过返回 ""）。"""
    return str(LAST.get(str(role or "aux")) or "")


def stats_text() -> str:
    try:
        from . import providers
        lines = []
        for role in ("aux", "bagu"):
            ch = providers.chain(role)
            chain = " → ".join(f"{p['provider']}:{p['model']}" for p in ch) or "（空）"
            dead = [p["provider"] for p in ch if _dead(p["provider"])]
            lines.append(f"· {role:5s} {chain}"
                         + (f"｜熔断：{','.join(dead)}" if dead else ""))
        return ("▍辅助模型\n" + "\n".join(lines)
                + f"\n· 调用 ok {STATS['ok']} / fail {STATS['fail']} {STATS['by']}")
    except Exception as e:
        return f"▍辅助模型\n· 读不到：{type(e).__name__}: {e}"
