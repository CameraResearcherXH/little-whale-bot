# services/conv_state.py
"""
对话状态（rolling conversation state）——把「更早的对话」压成 5 类可接续状态。

参考 MaiBot 的 context compaction（只借分类思路，不抄代码）。

为什么要它（用户 2026-11-19）：
  我们现在的做法是「只留最近 N 条 + 一句『更早的已被折叠』」。
  结果是：话题一长，她就只记得最近几句；跨天/重启更是完全接不上
  「上次说到哪、答应了谁什么、还有什么事没做完」。

它和现有设计的关系（**不覆盖，只补一层**）：
  · 最近 N 条原文：不动（最鲜活，模型最信这个）；
  · 词条 lorebook：不动（那是「知道什么」——设定、梗、事实）；
  · 每日总结：不动（那是「昨天干了什么」）；
  · **本模块**：补一个「这段对话进行到哪了」的滚动状态，
    只在历史被折叠时才有内容，且**永远排在历史块前面**（越靠前越像背景）。

五类（每条信息只放一处）：
  topics      当前话题（含指代关系）
  background  关键背景（人物/关系/事件；区分事实、转述、猜测、玩笑）
  progress    进展与结论（完成状态以实际结果为准）
  pending     未完事项（未答问题、承诺，注明是谁的）
  agreements  对话约定（谁提的、对谁有效、过期就删）

配置（.env）：
  CONV_STATE_ENABLED=true
  CONV_STATE_MODEL=（默认跟 XAI_MODEL）
  CONV_STATE_MIN_INTERVAL=150    # 同一会话两次压缩的最小间隔（秒）
  CONV_STATE_MAX_CHARS=420       # 注入块的最大长度
"""
from core import tuning

import json
import os
import re
import time
from pathlib import Path

try:
    import httpx
except Exception:  # 离线自检/没装依赖时也能 import
    httpx = None

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

from .config import BOT_MODE, PROXY, XAI_API_KEY, XAI_BASE_URL, XAI_MODEL

ENABLED = os.getenv("CONV_STATE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
# 2026-11-24：由 providers 决定（CONV_STATE_PROVIDER / CONV_STATE_MODEL）
from .providers import (resolve as _resolve_provider,
                        call_tokens as _call_tokens)  # noqa: E402

_CS_P = _resolve_provider("conv_state")
MODEL = _CS_P["model"]
XAI_API_KEY = _CS_P["api_key"]
XAI_BASE_URL = _CS_P["base_url"].rstrip("/")
XAI_MODEL = _CS_P["model"]
MIN_INTERVAL = tuning.f("CONV_STATE_MIN_INTERVAL")
# 「未完事项」超过这么久没再被提到就丢掉 —— 真机：你需唱《年轮》从 12-05 挂到 12-07，
# 一直占着 pending，每轮都在提醒她「还有事没做」。
PENDING_TTL = float(os.getenv("CONV_STATE_PENDING_TTL", "7200"))
# 更早的概要保留几段（每段是一次历史快照），她可以自己 [[[SUMMARY|n]]] 往前看
SEG_KEEP = int(os.getenv("CONV_STATE_SEG_KEEP", "6"))
# 归档间隔：10s 一压的话相邻两版几乎一样，归档了也没意义。
# 3 分钟一档 → 6 段大概能覆盖最近 18 分钟。
SEG_MIN_GAP = float(os.getenv("CONV_STATE_SEG_MIN_GAP", "180"))
MAX_CHARS = tuning.i("CONV_STATE_MAX_CHARS")
TIMEOUT = tuning.f("CONV_STATE_TIMEOUT")

STATE_DIR = Path("data/state")
_LABELS = {
    # 2026-12-07 用户：这玩意儿是「几分钟前的」，标「当前」会让模型当成现在在聊的。
    "topics": "刚才在聊（可能已经过去了，当前以最近 8 条原文为准）",
    "background": "关键背景",
    "progress": "进展与结论",
    "pending": "未完事项",
    "agreements": "对话约定",
}
_ORDER = ("topics", "background", "progress", "pending", "agreements")

# key -> 上次压缩时间 / 上次输入指纹（防重复压同一段）
_LAST_AT = {}
_LAST_SIG = {}
_WARNED = set()


def enabled() -> bool:
    return bool(ENABLED and BOT_MODE != "mock" and XAI_API_KEY and httpx is not None)


def _safe(key: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "_", str(key or ""))[:80] or "default"


def _path(key: str) -> Path:
    return STATE_DIR / f"{_safe(key)}.json"


def get(key: str) -> dict:
    """读状态；坏文件当作空，不抛。"""
    try:
        p = _path(key)
        if not p.exists():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        out = {}
        for k in _ORDER:
            v = data.get(k)
            if isinstance(v, list):
                out[k] = [str(x).strip() for x in v if str(x).strip()][:6]
        if out:
            out["_at"] = float(data.get("_at") or 0)
            if isinstance(data.get("_pending_at"), dict):
                out["_pending_at"] = data["_pending_at"]
        return out
    except Exception:
        return {}


def _load_all(key: str) -> dict:
    """读完整 json（含 _segs / _pending_at 这些内部字段）。"""
    try:
        p = _path(key)
        if not p.exists():
            return {}
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(key: str, data: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _path(key).write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        logger.debug(f"[CONV-STATE] 写入失败 {key}: {type(e).__name__}: {e}")


def render(key: str) -> str:
    """渲染成 prompt 里的一段；没内容返回空串。"""
    st = get(key)
    if not st:
        return ""
    lines = []
    _now = time.time()
    _pat = st.get("_pending_at") or {}
    for k in _ORDER:
        vals = st.get(k) or []
        if k == "pending" and _pat:
            vals = [v for v in vals
                    if _now - float(_pat.get(v) or _now) <= PENDING_TTL]
        if not vals:
            continue
        body = "；".join(vals[:3])
        lines.append(f"· {_LABELS[k]}：{body}")
    if not lines:
        return ""
    text = ("▍这段对话之前的状态（更早的内容已压缩，用来接上文；"
            "**当下在聊什么只看下面最近几条原文**，这里只是背景）\n"
            + "\n".join(lines))
    # 2026-12-07 用户：「她现在关注这段概要，多少字，也可以看更早一些，
    # 看她自己要不要看」——所以只给「还有几段 + 时间 + 字数」，
    # 要不要展开由她写 [[[SUMMARY|n]]] 决定。
    segs = _load_all(key).get("_segs") or []
    if segs:
        _chars = max(1, len(text) // max(1, len(segs)))
        _times = "、".join(
            time.strftime("%H:%M", time.localtime(float(x.get("at") or 0)))
            for x in segs[-3:])
        text += (f"\n· 这段概要约 {len(text)} 字；更早还有 {len(segs)} 段"
                 f"（最近几段：{_times}，每段约 {_chars} 字）。"
                 f"要看就写 `[[[SUMMARY|1]]]`（1 = 往前第 1 段），不用就无视。")
    return text[:MAX_CHARS]


def _self_names(key: str) -> list:
    """她在这个会话里可能被叫的名字（人格名 + 群名片/昵称）。"""
    names: list = []
    try:
        from . import persona
        cur, _ = persona.persona_for(key)
        if cur:
            names.append(str(cur))
    except Exception:
        pass
    try:
        gid = str(key)[len("group_"):] if str(key).startswith("group_") else ""
        if gid:
            from . import group_roster, identity
            cache = getattr(group_roster, "_CACHE", {}).get(gid)
            members = (cache[1] if isinstance(cache, (tuple, list)) and len(cache) > 1
                       else []) or []
            sid = str(identity.canonical() or "")
            for m in members:
                if not isinstance(m, dict):
                    continue
                if sid and str(m.get("user_id") or "") == sid:
                    for k in ("card", "nickname"):
                        v = str(m.get(k) or "").strip()
                        if v:
                            names.append(v)
    except Exception:
        pass
    return [n for n in dict.fromkeys(names) if len(n) >= 2]

def _build_prompt(old: dict, lines) -> str:
    prev = {k: (old.get(k) or []) for k in _ORDER}
    body = "\n".join(f"- {str(x)[:160]}" for x in list(lines)[-24:])
    return (
        "你在维护一段聊天对话的「可接续状态」。只输出 JSON，不要解释。\n\n"
        f"已有的状态（可能为空）：\n{json.dumps(prev, ensure_ascii=False)}\n\n"
        f"最近这段对话（由旧到新）：\n{body}\n\n"
        "请把「已有状态 + 这段对话」合并成新的状态，规则：\n"
        "· 五个字段都必须存在，值都是字符串数组，每项一句话、不超过 30 字；\n"
        "· **已有状态里已经有的信息不要重复写**，只补充这段对话里新出现的内容；\n"
        "· **已经回复过 / 已经做完的事**：从 pending 移到 progress，并在句末标「（已回）」；\n"
        "  不要留在 pending 里，否则下一轮她会当成没回再答一遍；\n"
        "· pending **只留这段对话里确实还没做、而且还有人惦记的事**，最多 3 条；\n"
        "  昨天/更早的旧承诺、这段对话里没人再提的，直接删掉（真机：一条「唱《年轮》」挂了三天）；\n"
        "· 每条信息只放一处，没有内容的字段给空数组；\n"
        "· topics：正在聊的主题，带上必要的指代关系（谁说的「那个」指什么）；\n"
        "· background：人物/关系/事件背景，注明说话人；区分事实、转述、猜测、玩笑；\n"
        "· progress：有结论的互动、已确认的结果；调用/答应本身不算完成；\n"
        "· pending：仍未回答的问题、没做完的事、承诺，写明是谁的；\n"
        "· agreements：对话中明确提出、对后续仍有效的要求（谁提的、对谁有效），过期的删掉；\n"
        # 2026-12-05：她自己的群名片（如「大肥鱼」）被摘要成第三人，
        # 下一轮她就回「你跟大肥鱼说的」。摘要里提到她自己一律写「你」。
        "· **提到她自己（这个群里的 AI）一律写「你」**，不要写她的昵称/群名片；\n"
        "· 每个字段最多 4 条，优先保留最近、最具体的。\n\n"
        '只输出：{"topics":[],"background":[],"progress":[],"pending":[],"agreements":[]}'
    )


def _parse(text: str) -> dict:
    t = str(text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}


async def update(key: str, lines, force: bool = False) -> bool:
    """
    把最近这段对话合并进状态。返回是否真的更新了。

    调用方不需要等它：chat/llm 里都是 create_task 丢出去，失败静默（不影响聊天）。
    """
    if not enabled() or not key:
        return False
    lines = [str(x).strip() for x in (lines or []) if str(x).strip()]
    if len(lines) < 6:      # 太短不值得压，也省 token
        return False
    now = time.time()
    sig = "|".join(lines[-3:])[:200]
    if not force:
        if now - float(_LAST_AT.get(key) or 0) < MIN_INTERVAL:
            return False
        if sig and sig == _LAST_SIG.get(key):
            return False

    old = get(key)
    prompt = _build_prompt(old, lines)
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "你只做对话状态压缩，不参与聊天，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        **_call_tokens("conv_state", 700),
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {XAI_API_KEY}", "Content-Type": "application/json"}
    kwargs = {"timeout": TIMEOUT}
    if PROXY:
        kwargs["proxy"] = PROXY

    _LAST_AT[key] = now
    _LAST_SIG[key] = sig
    _t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            try:
                r = await client.post(f"{XAI_BASE_URL}/chat/completions",
                                      headers=headers, json=payload)
                r.raise_for_status()
            except Exception:
                payload.pop("response_format", None)
                r = await client.post(f"{XAI_BASE_URL}/chat/completions",
                                      headers=headers, json=payload)
                r.raise_for_status()
            data = r.json()
            try:
                from . import llm_usage as _lu
                _lu.record_from_response(data, purpose="conv_state")
            except Exception:
                pass
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    except Exception as e:
        if key not in _WARNED:
            _WARNED.add(key)
            logger.warning(f"[CONV-STATE] {key} 压缩失败（不影响聊天）: {type(e).__name__}: {e}")
        else:
            logger.debug(f"[CONV-STATE] {key} 压缩失败: {type(e).__name__}: {e}")
        return False

    obj = _parse(content)
    if not isinstance(obj, dict):
        return False
    try:
        from . import agent_trace
        agent_trace.dump("conv_state", key, MODEL, prompt, content,
                         ms=(time.monotonic() - _t0) * 1000)
    except Exception:
        pass
    _SELF_NAMES = _self_names(key)
    _now = time.time()
    _prev_at = dict((old or {}).get("_pending_at") or {})
    _pend_at = {}
    out = {"_at": _now}
    got = 0
    for k in _ORDER:
        vals = obj.get(k)
        if isinstance(vals, str):
            vals = [vals]
        if not isinstance(vals, list):
            vals = []
        clean = []
        for v in vals[:4]:
            v = str(v or "").strip()
            for _sn in _SELF_NAMES:
                if _sn in v:
                    v = v.replace(_sn, "你")
            if v and v not in clean:
                clean.append(v[:60])
        if k == "pending":
            # 旧条目沿用第一次出现的时间；超过 TTL 的直接丢
            kept = []
            for v in clean:
                t0 = float(_prev_at.get(v) or _now)
                if _now - t0 <= PENDING_TTL:
                    kept.append(v)
                    _pend_at[v] = t0
            clean = kept
        out[k] = clean
        got += len(clean)
    if not got:
        return False
    out["_pending_at"] = _pend_at
    # 归档上一版概要（她自己可以往前翻）
    try:
        _prev = _load_all(key)
        _prev_at = float(_prev.get("_at") or 0)
        _segs = list(_prev.get("_segs") or [])
        # 只有「上一版已经放了 3 分钟」才归档，避免 6 段全是 10 秒内的近重复
        if (_prev and _prev.get("topics")
                and (_now - _prev_at) >= SEG_MIN_GAP):
            _segs.append({k: _prev.get(k) or [] for k in _ORDER} | {"at": _prev_at})
        if _segs:
            out["_segs"] = _segs[-SEG_KEEP:]
    except Exception:
        pass
    _save(key, out)
    logger.info(f"[CONV-STATE] {key} 状态更新："
                + "｜".join(f"{_LABELS[k]}{len(out.get(k) or [])}" for k in _ORDER))
    return True


_RUNNING: set = set()


def maybe_update(key: str, lines) -> None:
    """
    非阻塞版：够条件就丢一个后台任务。调用方不需要 await。

    ⚠️ 只在有事件循环时调用（nonebot 里总是有）；没有循环就静默跳过。
    2026-12-07：间隔默认 10 秒（原来 300），同一会话同时只跑一个，
    上一次没跑完就直接跳过，避免群聊刷屏时堆一串压缩任务。
    """
    if not enabled() or not key:
        return
    if key in _RUNNING:
        return
    now = time.time()
    if now - float(_LAST_AT.get(key) or 0) < MIN_INTERVAL:
        return
    _RUNNING.add(key)

    async def _run():
        try:
            await update(key, lines)
        finally:
            _RUNNING.discard(key)

    try:
        import asyncio
        asyncio.get_running_loop().create_task(_run())
    except RuntimeError:
        _RUNNING.discard(key)
        return
    except Exception:
        _RUNNING.discard(key)
        return


def expand(key: str, n) -> str:
    """把「更早的第 n 段概要」展开成 prompt 块（n 从 1 开始，1 = 最近的一段旧的）。"""
    try:
        n = int(str(n or "1").strip() or 1)
    except Exception:
        n = 1
    segs = _load_all(key).get("_segs") or []
    if not segs:
        return ""
    idx = len(segs) - n
    if idx < 0:
        return f"（没有更早的概要了，最多往前 {len(segs)} 段）"
    seg = segs[idx]
    ts = float(seg.get("at") or 0)
    lines = [f"▍更早的概要（往前第 {n} 段，{time.strftime('%H:%M', time.localtime(ts))}）"]
    for k in _ORDER:
        vals = seg.get(k) or []
        if vals:
            lines.append(f"· {_LABELS[k].split('（')[0]}：{'；'.join(vals[:4])}")
    if len(lines) == 1:
        return ""
    return "\n".join(lines)


def clear(key: str) -> None:
    _LAST_AT.pop(key, None)
    _LAST_SIG.pop(key, None)
    try:
        p = _path(key)
        if p.exists():
            p.unlink()
    except Exception:
        pass
