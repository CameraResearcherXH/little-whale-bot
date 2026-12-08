# services/media_focus.py
"""「她关注/处理过的媒体」登记簿。

2026-12-08 用户：
  「群聊现场里的图片带上内容 —— 这个我的意思不是每张图都要带，
    而是她关注的处理过的图或者转发消息或者视频等等。」

所以 ▍群聊现场 里**不是**所有图都补识图内容（那样每屏都塞满 NSFW 描述，
还会把没看的图也当成她看过）。只有这几种才补：

  ① 她调了 look_image / vision_source 明确看的那条（消息号能定位到）；
  ② 她调了 video_understand / open_link 处理当前这条（当前消息号）；
  ③ 上面两类在 TTL 内（默认 30 分钟）都算「她关注过」。

登记键是 (session_key, message_id)。群聊现场渲染时按 `mids()` 过滤，
不在册的图仍然只显示 `[图片]`。
"""
from __future__ import annotations

import os
import time

# 关注有效期：她 30 分钟前看过的那张图，现场里还能看出内容；
# 再久就退回占位符，避免旧图描述一直占着版面。
TTL = float(os.getenv("MEDIA_FOCUS_TTL", "1800") or 1800)
MAX_PER_SESSION = 40

_FOCUS: dict[str, dict[str, float]] = {}


def _gc(session: str, now: float) -> dict:
    d = _FOCUS.setdefault(session, {})
    for mid, ts in list(d.items()):
        if now - ts > TTL:
            d.pop(mid, None)
    if len(d) > MAX_PER_SESSION:
        for mid, _ in sorted(d.items(), key=lambda kv: kv[1])[
                : len(d) - MAX_PER_SESSION]:
            d.pop(mid, None)
    return d


def note(session: str, *mids) -> int:
    """登记她刚处理过的消息号（空号自动跳过）。返回登记成功的条数。"""
    sk = str(session or "").strip()
    if not sk:
        return 0
    now = time.time()
    d = _gc(sk, now)
    n = 0
    for mid in mids:
        m = str(mid or "").strip()
        if m and m not in ("0", "None"):
            d[m] = now
            n += 1
    return n


def mids(session: str) -> set:
    """当前还算「她关注过」的消息号集合。"""
    sk = str(session or "").strip()
    if not sk:
        return set()
    return set(_gc(sk, time.time()).keys())


def has(session: str, mid: str) -> bool:
    return str(mid or "").strip() in mids(session)


def reset(session: str = "") -> None:
    if session:
        _FOCUS.pop(str(session), None)
    else:
        _FOCUS.clear()


def stats_text(session: str = "") -> str:
    if session:
        return f"关注 {len(mids(session))} 条（TTL {TTL:.0f}s）"
    return f"{len(_FOCUS)} 个会话有登记（TTL {TTL:.0f}s）"
