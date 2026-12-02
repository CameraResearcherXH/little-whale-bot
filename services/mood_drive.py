# services/mood_drive.py
"""心情驱动的接话（2026-12-01 用户设计，替代「冷却 + 概率」那一套）。

用户的原始设计：

  「改成『好感 × 时间系数（单独这个人导致的心情阈值）』——时间系数比如 1 分钟，
    那么 1 分钟内这个人导致的心情阈值加起来 × 这个人的当前好感 > 阈值，
    就触发对这个人的引用接话。算是被这个人的话题唤醒并描述事情和心情背景。
    这是因为人接话，引用接话。

    还有一个因为事件接话。『时间系数（事件心情）』，某一件事在一段时间导致
    心情阈值超过某个阈值后，则对这件事去接话，不一定引用接话。
    描述事情和这件事导致你的心情。

    第一个接话状态会增加好感。第二个会记录她更喜欢哪些事情（感兴趣的事）。」

所以本模块只做**判定**，不做发送、不改心情：
  · 数据源：`mood.recent_shifts()` 的流水（reason=observe 的真实判读波动）
  · 人驱动：按 `about_qq` 聚合 |Δ|，× 该人好感 → 过阈值
  · 事件驱动：没有归属到具体人的 |Δ| 聚合 → 过阈值

量纲：流水里的 `delta` 是**内部口径**（外口径 ×100），
      `dv=0.012` → `delta=1.2`；阈值也用内部口径，避免和外口径混用。
"""
from __future__ import annotations

import time

from core import tuning

from . import mood

ENABLED = str(tuning.i("MOOD_DRIVE_ENABLED")) != "0"
WINDOW_SEC = tuning.f("MOOD_DRIVE_WINDOW_SEC")
PERSON_TH = tuning.f("MOOD_DRIVE_PERSON_TH")
EVENT_TH = tuning.f("MOOD_DRIVE_EVENT_TH")
PERSON_TOP = int(tuning.i("MOOD_DRIVE_PERSON_TOP"))

# 不算「某个人」的伪 QQ（她自己 / 空 / 群）
_SKIP_QQ = {"", "0", "None", "none"}


def _intimacy(qq: str) -> float:
    """这个人的当前好感（0~1）。查不到按 0.5 中性算。"""
    try:
        from . import profiles
        v = float(profiles.intimacy(str(qq or "")))
    except Exception:
        return 0.5
    return max(0.0, min(1.0, v))


def _name_of(qq: str, gid: str = "") -> str:
    """尽量给个可读称呼；查不到就返回 QQ 号。

    2026-12-01：原来找 profiles.display_name / name_of / nickname —— 这三个函数
    都不存在，所以永远回退成纯 QQ 号（prompt 里会出现「**100000012** 让你心里…」）。
    改成全站统一的 profiles.call_of()，带 gid 时优先用本群称呼。
    """
    q = str(qq or "").strip()
    if not q:
        return ""
    try:
        from . import profiles
        n = str(profiles.call_of(q, "", str(gid or "")) or "").strip()
        if n:
            return n
    except Exception:
        pass
    return q


def scan(session_key: str, *, now: float | None = None) -> dict:
    """扫最近 `WINDOW_SEC` 的心情流水，给出两条通路的判定结果。

    返回：
        {
          "window": 60.0,
          "person": {"ok": bool, "qq": "", "name": "", "score": 0.0,
                     "sum": 0.0, "affinity": 0.0, "items": [...]},
          "event":  {"ok": bool, "sum": 0.0, "items": [...]},
          "ready": bool,      # 两条通路任意一条成立
        }
    """
    out = {
        "window": WINDOW_SEC,
        "person": {"ok": False, "qq": "", "name": "", "score": 0.0,
                   "sum": 0.0, "affinity": 0.0, "items": []},
        "event": {"ok": False, "sum": 0.0, "items": []},
        "ready": False,
    }
    if not ENABLED:
        return out

    now = float(now if now is not None else time.time())
    since = now - max(1.0, WINDOW_SEC)
    try:
        rows = mood.recent_shifts(since, limit=400)
    except Exception:
        rows = []

    key = str(session_key or "")
    # 本群称呼要用 gid 去查（同一个人在不同群可能叫不同名字）
    _gid = key[6:] if key.startswith("group_") else ""
    persons: dict = {}
    event_sum = 0.0
    event_items: list = []

    for r in rows:
        try:
            if str(r.get("reason") or "") != "observe":
                continue                      # 只认真实判读，不认锚点/护栏纠偏
            if str(r.get("session") or "") != key:
                continue
            at = float(r.get("at") or 0.0)
            if at < since:
                continue
            d = abs(float(r.get("delta") or 0.0))
            if d <= 0:
                continue
        except Exception:
            continue
        qq = str(r.get("about_qq") or "").strip()
        if qq in _SKIP_QQ:
            event_sum += d
            event_items.append(r)
            continue
        slot = persons.setdefault(qq, {"sum": 0.0, "items": []})
        slot["sum"] += d
        slot["items"].append(r)

    # 人驱动：|Δ| 累加 × 好感（好感 0 → ×0.5，好感 1 → ×1.5）
    best = None
    for qq, slot in persons.items():
        aff = _intimacy(qq)
        score = slot["sum"] * (0.5 + aff)
        if best is None or score > best["score"]:
            best = {"qq": qq, "sum": round(slot["sum"], 2),
                    "affinity": round(aff, 2), "score": round(score, 2),
                    "items": slot["items"][-6:]}
    if best and best["score"] >= PERSON_TH:
        best.update({"ok": True, "name": _name_of(best["qq"], _gid)})
        out["person"] = best

    # 事件驱动
    out["event"] = {"ok": event_sum >= EVENT_TH,
                    "sum": round(event_sum, 2),
                    "items": event_items[-6:]}

    out["ready"] = bool(out["person"].get("ok") or out["event"].get("ok"))
    return out


def _line_of(r: dict) -> str:
    """把一条流水渲染成一句可读的「事 + 心情」。"""
    mind = str(r.get("mind") or "").strip()
    label = str(r.get("label") or "").strip()
    emo = str(r.get("emotion") or "").strip()
    why = mind or label or emo or "心里动了一下"
    d = float(r.get("delta") or 0.0)
    arrow = "往上" if d > 0 else "往下"
    return f"· {why}（心情{arrow} {abs(d):.1f}）"


def render_prompt(res: dict) -> str:
    """把判定结果渲染成给模型的提示（人驱动优先，其次事件）。"""
    p = (res or {}).get("person") or {}
    e = (res or {}).get("event") or {}
    if p.get("ok"):
        who = p.get("name") or p.get("qq")
        lines = [_line_of(r) for r in (p.get("items") or [])]
        body = "\n".join([x for x in lines if x])
        return (
            "（系统提示：刚才这几句里，"
            f"**{who}** 让你心里明显动了几下——不是别人，就是他。\n"
            f"{body}\n"
            f"你对他的好感是 {p.get('affinity')}。\n"
            "所以这一轮你被**他**的话唤醒了：可以主动接他这一句（引用他那条），"
            "说清楚①他说的这件事②这件事让你什么心情。"
            "不用客套、不用解释为什么突然说话，像人那样自然地插一句。\n"
            "如果这时候实在不想说，只输出 (不想回复)。）"
        )
    if e.get("ok"):
        lines = [_line_of(r) for r in (e.get("items") or [])]
        body = "\n".join([x for x in lines if x])
        return (
            "（系统提示：刚才群里那件事让你心里攒了一股劲，"
            "不是某一个人单独给你的，是这件事本身。\n"
            f"{body}\n"
            "这一轮你可以对**这件事**说一句（不一定要引用谁）："
            "说清楚①这件事②它让你什么心情。\n"
            "如果这时候实在不想说，只输出 (不想回复)。）"
        )
    return ""


def note_person_reply(qq: str) -> None:
    """人驱动接话成功后：给这个人加一点好感（用户设计：第一个状态会增加好感）。"""
    try:
        from . import profiles
        f = getattr(profiles, "bump_intimacy", None) or getattr(profiles, "add_intimacy", None)
        if callable(f):
            f(str(qq or ""), 0.02)
    except Exception:
        pass


def note_event_interest(text) -> None:
    """事件驱动接话成功后：记下「她更感兴趣的事」（用户设计：第二个会记录兴趣）。

    text 可以是字符串，也可以是列表 —— 传列表时**逐条**记，
    别把几件事拼成一句（拼完去重会失灵，读起来也不像一件事）。
    """
    parts = [str(x) for x in text] if isinstance(text, (list, tuple)) else [str(text or "")]
    try:
        from . import interest
        for p in parts:
            t = p.strip()
            if t:
                interest.remember(t[:60], src="mood_drive")
    except Exception:
        pass
