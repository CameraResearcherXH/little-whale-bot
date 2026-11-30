# services/mood_impulse.py
"""
心情冲动（2026-11-30）：心情真的被一件事推低/推高之后，给她一次「主动做点什么」的机会。

用户：「心情导致想安静 / 想找人倾诉 / 喜欢的事情找人分享，这些都需要加主动唤醒，
否则功能名存实亡。」

为什么单独一层：
  · 心情数值本身只影响语气和插话概率（mood_factors），没人说话时就完全没表现；
  · 又不能在 status_block 里写死「v < -0.3 就必须安静」——设计上安静/倾诉由模型
    结合档案自己决定（见 mood.status_block 的注释）。
  · 所以这里只负责「递一个念头」：扫心情流水里真正的大波动，限频后交给 chat，
    由 chat 决定是私聊找人说说，还是在群里醒来自己决定开口/安静。

只读 mood_history.jsonl（reason=observe 的事件），不重新判读、不改心情。
"""
import json
import os
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

from . import mood

ENABLED = os.getenv("MOOD_IMPULSE", "true").lower() in ("1", "true", "yes", "on")
CHECK_SEC = 180.0
# 只看最近 6 小时的波动；更早的事不叫「现在这股劲」
LOOKBACK_SEC = 6 * 3600.0
# 事件本身要够大（history 里 delta 是外口径 ×100）
MIN_DELTA = 17.0
# 推到这个水平才算「很低 / 很高」（内口径 -100~100）
DOWN_V = -20.0
UP_V = 25.0
# 同一个会话两次冲动之间至少隔多久
COOLDOWN_H = 3.0
# 一天最多递几次（全局，防止一直扫同一批流水）
MAX_PER_DAY = 3
# 不打扰时段（小时，左闭右开，和主动私聊默认一致）
QUIET_START = int(os.getenv("MOOD_IMPULSE_QUIET_START", "1") or 1)
QUIET_END = int(os.getenv("MOOD_IMPULSE_QUIET_END", "9") or 9)

STATE_FILE = Path(os.getenv("MOOD_IMPULSE_FILE", "data/mood_impulse.json"))


def _load() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def in_quiet(now: float = None) -> bool:
    h = time.localtime(float(now or time.time())).tm_hour
    if QUIET_START <= QUIET_END:
        return QUIET_START <= h < QUIET_END
    return h >= QUIET_START or h < QUIET_END


def next_impulse(now: float = None) -> dict:
    """扫一遍流水，返回一条要递的冲动；没有就返回 {}。

    返回：{session, kind: "down"/"up", delta, value, src, mind, about_qq, at}
    """
    if not ENABLED or mood.MOOD_SCOPE == "global":
        # 全局心情没有会话归属，不知道该在哪儿醒 → 不递
        return {}
    now = float(now or time.time())
    st = _load()
    since = float(st.get("seen") or (now - LOOKBACK_SEC))
    # 看过就推进游标：被限频/不适合的旧事不能每 3 分钟反复冒出来
    st["seen"] = now
    if str(st.get("day") or "") != _today(now):
        st["day"], st["count"] = _today(now), 0
    if in_quiet(now):
        _save(st)
        return {}
    if int(st.get("count") or 0) >= MAX_PER_DAY:
        _save(st)
        return {}

    try:
        rows = mood.recent_shifts(since, limit=400)
    except Exception:
        rows = []
    fired = st.get("fired") or {}
    found = {}
    for rec in reversed(rows):
        try:
            if str(rec.get("reason") or "") != "observe":
                continue
            sk = str(rec.get("session") or "")
            if not (sk.startswith("group_") or sk.startswith("private_")):
                continue
            delta = float(rec.get("delta") or 0.0)
            value = float(rec.get("value") or 0.0)
            if abs(delta) < MIN_DELTA:
                continue
            kind = ""
            if delta < 0 and value <= DOWN_V:
                kind = "down"
            elif delta > 0 and value >= UP_V:
                kind = "up"
            if not kind:
                continue
            prev = fired.get(sk) or {}
            if now - float(prev.get("at") or 0) < COOLDOWN_H * 3600:
                continue
            found = {
                "session": sk,
                "kind": kind,
                "delta": round(delta, 2),
                "value": round(value, 2),
                "src": str(rec.get("src") or ""),
                "mind": str(rec.get("mind") or ""),
                "about_qq": str(rec.get("about_qq") or ""),
                "at": float(rec.get("at") or now),
            }
            break
        except Exception:
            continue
    _save(st)
    return found


def mark_fired(imp: dict, surface: str) -> None:
    """真递出去了（含私聊 dry-run 已生成/群唤醒已入队）：记冷却和当日次数。"""
    sk = str((imp or {}).get("session") or "")
    if not sk:
        return
    now = time.time()
    st = _load()
    if str(st.get("day") or "") != _today(now):
        st["day"], st["count"] = _today(now), 0
    fired = st.get("fired") or {}
    fired[sk] = {"at": now, "kind": str(imp.get("kind") or ""),
                 "surface": str(surface or ""), "src": str(imp.get("src") or "")[:60]}
    st["fired"] = fired
    st["count"] = int(st.get("count") or 0) + 1
    _save(st)
    logger.info(f"[IMPULSE] {sk} {imp.get('kind')}（{imp.get('value'):+.1f}）"
                f"→ {surface}")


def status_text() -> str:
    st = _load()
    seen = float(st.get("seen") or 0)
    when = time.strftime("%m-%d %H:%M", time.localtime(seen)) if seen else "—"
    return (f"心情冲动：{'开' if ENABLED else '关'}｜上次扫描 {when}｜"
            f"今日 {int(st.get('count') or 0)}/{MAX_PER_DAY}｜"
            f"阈值 Δ{MIN_DELTA:.0f} / v≤{DOWN_V:.0f} 或 v≥{UP_V:.0f}")
