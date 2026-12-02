# services/interest.py
"""她「更感兴趣的事」—— 事件驱动接话成功时记一条，供以后翻看 / 提示用。

用户 2026-12-01 设计（心情驱动第二条通路）：
  「第二个（事件驱动接话）会记录她更喜欢哪些事情（感兴趣的事）。」

和 memory_v2 的分工：
  · memory_v2 —— 具体某天发生了什么（带时间、带人、带情绪刻痕）；
  · interest   —— 跨事件的**偏好**（「她爱听人聊 AI 画画」「她爱看群友斗嘴」），
                 不绑某一天，靠同一件事反复出现累积分量。

存储：`data/interests.json`
  {"items": [{"text": ..., "key": ..., "count": 3,
              "first": ts, "last": ts, "src": ...}, ...]}
  · 同一件事重复出现 → count+1、刷新 last，不新增行（避免刷屏式重复）；
  · 超过 MAX_ITEMS 条时按 `count × 新鲜度` 淘汰最弱的。

失败绝不抛：记兴趣失败不该影响聊天。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

FILE = Path("data/interests.json")
MAX_ITEMS = 200
# 半衰期：30 天没再出现的兴趣，权重掉一半（但不会消失，count 还在）
HALF_LIFE_DAYS = 30.0
_TEXT_MAX = 80
# 归一化：只留中英文数字，用来判「是不是同一件事」
_NORM = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)


def _norm(text: str) -> str:
    return _NORM.sub("", str(text or ""))[:40].lower()


def _load() -> dict:
    try:
        raw = FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.debug(f"[INTEREST] 读取失败: {type(e).__name__}: {e}")
    return {"items": []}


def _save(data: dict) -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(FILE)
    except Exception as e:
        logger.debug(f"[INTEREST] 写入失败: {type(e).__name__}: {e}")


def _weight(it: dict, now: float) -> float:
    """count × 新鲜度：常出现的排前面，但很久没出现的会被后来者超过。"""
    last = float(it.get("last") or it.get("first") or 0)
    age = max(0.0, (now - last) / 86400.0)
    fresh = 0.5 ** (age / HALF_LIFE_DAYS)
    return max(1, int(it.get("count") or 1)) * fresh


def remember(text: str, *, src: str = "", qq: str = "") -> dict | None:
    """记一条「她感兴趣的事」。同一件事重复记 → 只累加次数。"""
    t = str(text or "").strip()[:_TEXT_MAX]
    if not t:
        return None
    key = _norm(t)
    if not key:
        return None

    now = time.time()
    data = _load()
    items = data.get("items") or []

    hit = None
    for it in items:
        if str(it.get("key") or _norm(it.get("text"))) == key:
            hit = it
            break

    if hit is not None:
        hit["count"] = max(1, int(hit.get("count") or 1)) + 1
        hit["last"] = now
        hit["key"] = key
        # 用更长的那句当展示文本（后出现的往往说得更完整）
        if len(t) > len(str(hit.get("text") or "")):
            hit["text"] = t
        if src:
            hit["src"] = str(src)[:60]
        if qq:
            hit["qq"] = str(qq)
        _n = hit["count"]
    else:
        hit = {"text": t, "key": key, "count": 1,
               "first": now, "last": now,
               "src": str(src or "")[:60], "qq": str(qq or "")}
        items.append(hit)
        _n = 1

    if len(items) > MAX_ITEMS:
        items.sort(key=lambda x: _weight(x, now), reverse=True)
        data["items"] = items[:MAX_ITEMS]
    else:
        data["items"] = items

    _save(data)
    try:
        logger.info(f"[INTEREST] {'+1' if _n > 1 else 'new'}（第 {_n} 次）{t[:40]}")
    except Exception:
        pass
    return dict(hit)


def items(limit: int = 10, *, min_count: int = 1) -> list:
    """按「次数 × 新鲜度」返回最感兴趣的事。"""
    now = time.time()
    rows = [it for it in (_load().get("items") or [])
            if int(it.get("count") or 1) >= max(1, int(min_count))]
    rows.sort(key=lambda x: _weight(x, now), reverse=True)
    return rows[:max(1, int(limit or 10))]


def render_lines(limit: int = 3) -> list:
    """渲染成给模型看的短句（暂时只给工具/复盘用，不自动注入 prompt）。"""
    out = []
    for it in items(limit):
        t = str(it.get("text") or "").strip()
        if not t:
            continue
        n = max(1, int(it.get("count") or 1))
        out.append(f"· {t}（提过 {n} 次）" if n > 1 else f"· {t}")
    return out


def clear() -> int:
    """清空（调试用）。返回清掉的条数。"""
    data = _load()
    n = len(data.get("items") or [])
    _save({"items": []})
    return n
