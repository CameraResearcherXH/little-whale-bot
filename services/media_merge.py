# services/media_merge.py
"""同一个人「图 + 文」合并成一轮（2026-12-05 用户设计）。

用户原话
--------
「如果这条消息处理中的 3 秒内又收到新的消息，且这轮没有处理完就一起处理，
  当然如果用户发消息处理完了这轮则不算这个机制。群聊的这个件必须是备的那个
  用户连续发实现这条件，而不是别人的消息也满足这个条件。」

为什么需要
----------
2026-12-05 真机（私聊 10:40）：
    10:40:24  老大发了一张猫猫 GIF      → vision_agent 接走，开始识别（60s+）
    10:40:30  老大：「看猫猫」          → chat 单独起了一轮
    10:40:38  她的思维链：「老大说看猫猫…我这边没有猫图工具」
    图还在识别，文字那轮**完全不知道有图** —— 用户看到的就是「图和文字一起发了，
    结果她不知道」。

设计
----
  · 图片开始识别时 `begin()` 登记 inflight（同步，在 create_task 之前，零竞态）；
  · 同一个人在这轮**没结束**前又发文字 → `offer_text()` 收进 follow，
    chat 不再单独起一轮（省一条重复回复）；
  · 识图轮入队前 `take_follow()` 取走，拼进 prompt（「他接着说：…」）；
  · 识图轮结束 `end()`；失败且 follow 没被消费 → 返回给 chat 兜底单独回一轮；
  · 群聊只认「同一个人连续」：别人插话时 `note_speaker()` 直接把 inflight 作废。

窗口
----
`TTL` 默认 15 秒（不是 3 秒）：用户说的 3 秒是「处理中」的直觉时长，但识图实测
要 10~60 秒，按 3 秒卡会把真机上「图 + 6 秒后的文字」漏掉。可用
`MEDIA_MERGE_TTL` 调；一旦这轮结束（end）就不再看窗口 —— 这正是用户要的
「处理完了这轮则不算」。
"""
from __future__ import annotations

import os
import time

try:
    TTL = float(os.getenv("MEDIA_MERGE_TTL", "15") or 15)
except Exception:
    TTL = 15.0

# session_key -> {uid, mid, ts, follow:[str], done:bool}
_INFLIGHT: dict = {}


def _session(session: str) -> str:
    return str(session or "").strip()


def begin(session: str, uid: str, mid: str = "", ttl: float = 0.0) -> None:
    """一张图开始识别。同步调用（在 create_task 之前）。"""
    sk = _session(session)
    if not sk:
        return
    # 顺手清掉 10 分钟前的旧登记，别让 dict 无限长
    _now = time.time()
    for _k in [k for k, v in _INFLIGHT.items()
               if _now - float(v.get("ts") or 0) > 600]:
        _INFLIGHT.pop(_k, None)
    _INFLIGHT[sk] = {
        "uid": str(uid or ""),
        "mid": str(mid or ""),
        "ts": time.time(),
        "ttl": float(ttl or TTL),
        "follow": [],
        "done": False,
    }


def inflight(session: str, uid: str = "") -> bool:
    """这轮识图还在处理吗（可选校验是不是同一个人）。"""
    rec = _INFLIGHT.get(_session(session))
    if not rec or rec.get("done"):
        return False
    if time.time() - float(rec.get("ts") or 0) > float(rec.get("ttl") or TTL):
        return False
    if uid and str(uid) != str(rec.get("uid") or ""):
        return False
    return True


def note_speaker(session: str, uid: str) -> None:
    """有人说话：群聊里别人插话 → 这轮不再合并（用户要求「必须同一个人连续」）。"""
    rec = _INFLIGHT.get(_session(session))
    if not rec or rec.get("done"):
        return
    if str(uid) != str(rec.get("uid") or ""):
        rec["done"] = True
        rec["why"] = "别人插话"


def offer_text(session: str, uid: str, text: str) -> bool:
    """同一人在识图期间发的文字 → 收下，返回 True（调用方不要再单独回）。"""
    rec = _INFLIGHT.get(_session(session))
    t = str(text or "").strip()
    if not rec or rec.get("done") or not t:
        return False
    if not inflight(session, uid):
        return False
    rec["follow"].append(t)
    return True


def take_follow(session: str) -> list:
    """识图轮取走待合并的文字（取走即消费）。"""
    rec = _INFLIGHT.get(_session(session))
    if not rec:
        return []
    out = [x for x in (rec.get("follow") or []) if str(x).strip()]
    rec["follow"] = []
    return out


def unconsumed(session: str, text: str) -> bool:
    """这句还在等识图轮消费吗（兜底任务用）。"""
    rec = _INFLIGHT.get(_session(session))
    if not rec:
        return False
    return str(text or "").strip() in [str(x).strip() for x in (rec.get("follow") or [])]


def is_done(session: str) -> bool:
    """这一轮识图是不是已经结束了（成功入队 / 失败 / 只看不回都算结束）。"""
    rec = _INFLIGHT.get(_session(session))
    return bool(rec and rec.get("done"))


def drop_text(session: str, text: str) -> None:
    rec = _INFLIGHT.get(_session(session))
    if not rec:
        return
    t = str(text or "").strip()
    rec["follow"] = [x for x in (rec.get("follow") or []) if str(x).strip() != t]


def end(session: str) -> list:
    """识图轮结束：标记 done（**不 pop**），返回还没被消费的文字。

    为什么不 pop：chat 的兜底任务要能在识图失败后判断「这句话没被接住」，
    pop 掉就查不到了（2026-12-05 自己踩的坑）。真正的清理在 `begin()` 里按时间做。
    """
    rec = _INFLIGHT.get(_session(session))
    if not rec:
        return []
    rec["done"] = True
    rec["ended_at"] = time.time()
    return [x for x in (rec.get("follow") or []) if str(x).strip()]
