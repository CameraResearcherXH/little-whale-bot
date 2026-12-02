# services/local_reflect.py
"""本地复盘：没有算力机 / `NODE_REFLECT=0` 时，用本机配置的模型写日记。

跟 `agent_client.reflection` 的区别：
  · node 版：把 bundle 丢给算力机的 qwen2，回 {journal, impression, archive_keywords}
  · 本地版：直接调 .env 里配的 provider（PROFILE_PROVIDER → 默认 deepseek），
            用同一条 REFLECT_INSTRUCTION，输出同样的 JSON。

注意：这不是「本地编造」——它仍然是一次真实的模型调用，只是不经过算力机。
      没配任何模型 key 时返回 None，调用方保持「复盘失败」而不是造假。

配置：
  LOCAL_REFLECT_PROVIDER=profile|roleplay|judge   （默认 profile）
  LOCAL_REFLECT_MODEL=                            （默认跟 provider）
  LOCAL_REFLECT_TIMEOUT=120
  LOCAL_REFLECT_MAX_CHARS=14000                   （bundle 压缩上限）
"""
from __future__ import annotations

import json
import os
import re
import time

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

ROLE = (os.getenv("LOCAL_REFLECT_PROVIDER", "profile") or "profile").strip()
TIMEOUT = max(10.0, float(os.getenv("LOCAL_REFLECT_TIMEOUT", "120") or 120))
MAX_CHARS = max(4000, int(float(os.getenv("LOCAL_REFLECT_MAX_CHARS", "14000") or 14000)))

# 跟 journal_agent.REFLECT_INSTRUCTION 保持一致；这里复制一份避免 services 反向依赖
INSTRUCTION = """你就是这个角色本人。下面是你过去两天的经历碎片、心情波动、人物画像和记忆目录。

请做三件事，严格按 JSON 返回：
1. journal：以第一人称写一篇「这两天的心路历程」，像写日记，不要用 Markdown 列表，
   把开心、烦躁、感动的事揉进去，200~400 字。要有情绪，不要总结体。
2. impression：从日记里提炼一句「对这个人的核心印象总结」，不超过 40 字。
   这是你以后对他说话时的固定人设锚点，要具体、要有温度，不要套话。
3. archive_keywords：判断哪些旧记忆已经过时/重复/不再需要，
   返回它们的**原文关键词**（不要编 id，id 你猜不准）。
   每条关键词要能在记忆原文里原样找到，5~15 字，最多 5 条；没有就空数组。

返回格式（只输出 JSON，不要任何解释）：
{"journal": "...", "impression": "...", "archive_keywords": ["白米饭", "翻唱"]}
"""


def _compact(bundle: dict) -> str:
    """把 bundle 压成模型看得懂、又不会爆 context 的一段文字。"""
    b = bundle or {}
    parts: list[str] = []

    persona = b.get("persona") or b.get("personality") or {}
    if isinstance(persona, dict) and persona:
        parts.append("【角色卡】")
        for k, v in list(persona.items())[:8]:
            parts.append(f"{k}: {str(v)[:400]}")

    profiles = b.get("profiles") or {}
    if isinstance(profiles, dict) and profiles:
        parts.append("\n【人物画像】")
        for who, p in list((profiles.get("profiles") or {}).items())[:6]:
            if isinstance(p, dict):
                desc = p.get("impression") or p.get("summary") or p.get("desc") or ""
                parts.append(f"{who}: {str(desc)[:200]}")
        for who, p in list((profiles.get("bonds") or {}).items())[:6]:
            if isinstance(p, dict):
                parts.append(f"{who} 好感: {p.get('affinity') or p.get('score') or ''}")

    mood = b.get("mood") or {}
    shifts = mood.get("shifts") if isinstance(mood, dict) else None
    if shifts:
        parts.append("\n【心情波动】")
        for s in list(shifts)[:12]:
            parts.append(str(s)[:160])

    details = b.get("window_details") or []
    if details:
        parts.append("\n【这两天的记忆】")
        for d in list(details)[:40]:
            if not isinstance(d, dict):
                continue
            parts.append(f"- {str(d.get('summary') or '')[:120]}"
                         f"｜{str(d.get('text_full') or '')[:260]}")

    catalog = b.get("catalog") or []
    if catalog:
        parts.append("\n【记忆目录】")
        for d in list(catalog)[:50]:
            if isinstance(d, dict):
                parts.append(f"- {str(d.get('summary') or '')[:100]}")

    text = "\n".join(parts)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n…（已截断）"
    return text


def _parse_json(raw: str) -> dict | None:
    s = str(raw or "").strip()
    if not s:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.M).strip()
    try:
        d = json.loads(s)
        return d if isinstance(d, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            return d if isinstance(d, dict) else None
        except Exception:
            return None
    return None


def _provider():
    try:
        from .providers import resolve
        p = resolve(ROLE)
        if not (p.get("api_key") and p.get("base_url")):
            p = resolve("roleplay")
        return p
    except Exception:
        return {}


async def reflection(bundle: dict, *, timeout: float | None = None) -> dict | None:
    """返回 {journal, impression, archive_keywords}；不可用/失败返回 None。"""
    p = _provider()
    key = str(p.get("api_key") or "").strip()
    base = str(p.get("base_url") or "").strip().rstrip("/")
    model = str(p.get("model") or "").strip()
    if not key or not base or not model:
        logger.warning("[REFLECT] 本地复盘不可用：没配模型（ROLEPLAY/PROFILE provider）")
        return None

    body = _compact(bundle)
    if not body.strip():
        logger.warning("[REFLECT] 本地复盘：bundle 是空的，跳过")
        return None

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": INSTRUCTION},
            {"role": "user", "content": body},
        ],
        "temperature": 0.8,
        "max_tokens": 1200,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    t0 = time.monotonic()
    try:
        import httpx
        proxy = (os.getenv("LOCAL_REFLECT_PROXY", "") or "").strip() or None
        kwargs = {"timeout": timeout or TIMEOUT}
        if proxy:
            kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**kwargs) as c:
            r = await c.post(f"{base}/chat/completions", headers=headers, json=payload)
            if r.status_code != 200:
                logger.warning(f"[REFLECT] 本地复盘 HTTP {r.status_code}: {r.text[:200]}")
                return None
            data = r.json() or {}
            raw = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    except Exception as e:
        logger.warning(f"[REFLECT] 本地复盘失败: {type(e).__name__}: {e}")
        return None

    out = _parse_json(raw)
    if not out:
        logger.warning(f"[REFLECT] 本地复盘返回不是 JSON（前 120 字）：{str(raw)[:120]}")
        return None
    out.setdefault("archive_keywords", [])
    logger.info(
        f"[REFLECT] 本地复盘完成：journal {len(str(out.get('journal') or ''))} 字"
        f"｜impression {len(str(out.get('impression') or ''))} 字"
        f"｜{(time.monotonic() - t0) * 1000:.0f}ms")
    return out


def status_text() -> str:
    p = _provider()
    ok = bool(p.get("api_key") and p.get("base_url"))
    return (f"· 本地复盘：{'可用' if ok else '未配置'}"
            f"（role={ROLE}｜model={p.get('model') or '?'}）")
