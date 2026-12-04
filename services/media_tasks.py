# services/media_tasks.py
"""媒体任务账本：多媒体消息「先记账、后台处理、处理完唤醒对话」。

用户 2026-11-30 定的方案：
  · 有人 @ / 引用她要她处理某条媒体（图/GIF/视频/卡片/转发/语音复读）时，
    当场**不硬答**；图片/动图默认静默处理，视频/卡片等长任务才回一句 ack
    （`MEDIA_ACK_IMAGE=0`，见 `ack_enabled`）；
  · 对应 skill 在后台跑（视觉/视频抽帧/语音复读…），跑完把摘要写进账本；
  · 再「唤醒」一轮对话：带上摘要 + 原消息，让她引用那条消息正式回答；
  · 回完 → answered。失败/超时 → failed/expired，也给她一个诚实的兜底说法。

状态机：
    pending ──start──▶ running ──finish──▶ done ──answer──▶ answered
       └────────────── fail ─────────────▶ failed
       └────────────── 超时 ──────────────▶ expired

约束：
  · 单飞：同一 (session_key, 来源 mid, kind) 只记一份，重复触发返回已有任务；
  · 并发：全局/单群都有上限，超了**不排队**（返回 None），调用方退回旧流程；
  · 账号只放内存：event/bot 不进磁盘，重启即丢（顺手把僵尸任务清掉）。
"""
import os
import threading
import time
import uuid

from core import tuning

MAX_TASKS = 200          # 账本上行数（超过就踢最老的已完结任务）
DETAIL_MAX = 1500        # 摘要落账上限（进 prompt 的那份更短，见 wake_text）
ROW_CHARS = 60           # 段内那一行的长度上限（标签上下文只放短摘要）

STATE_PENDING = "pending"
STATE_RUNNING = "running"
STATE_DONE = "done"
STATE_ANSWERED = "answered"
STATE_FAILED = "failed"
STATE_EXPIRED = "expired"

_KIND_LABEL = {
    "image": "图片", "gif": "动图", "video": "视频",
    "card": "卡片", "forward": "转发消息", "voice": "语音",
    "repeat": "语音复读", "card_audio": "卡片音频",
}

# ack 文案（用户 2026-11-30：「按照 ack 文案」）。
# 原则：短、第一人称、承诺「看完回你」；引用原消息发出去，别单独刷屏。
_ACK = {
    "image": "这条图我正在看，看完再回你哦",
    "gif": "这个动图我正在看，看完再回你哦",
    "video": "视频我在看，看完再回你哦",
    "card": "这张卡片我在看，看完再回你哦",
    "forward": "这串转发我在看，看完再回你哦",
    "voice": "这条语音我在听，听完再回你哦",
    "repeat": "在复读了，弄好就发你",
    "card_audio": "稍等哦，我听一下就复读",
}
_ACK_DEFAULT = "这条我正在看，看完再回你哦"

_LOCK = threading.Lock()
_TASKS: dict = {}        # tid -> task dict
_ORDER: list = []        # tid，按创建时间
_WAKER = {"fn": None}
_SONG_WAKER = {"fn": None}


def defer_enabled() -> bool:
    """总开关：MEDIA_DEFER=off 时整套退回「旧流程」（识图当场入队回）。"""
    return os.getenv("MEDIA_DEFER", "on").strip().lower() not in (
        "off", "0", "false", "no", "关")


def ack_enabled(kind: str = "") -> bool:
    """要不要先发「我正在看」。

    用户 2026-12-04：图/动图不要先打一句「这条图我正在看」，
    等识别完直接给正式回复；视频/卡片等长任务仍保留 ack。
    """
    v = os.getenv("MEDIA_ACK", "").strip().lower()
    if v in ("off", "0", "false", "no", "关"):
        return False
    if str(kind or "") in ("image", "gif"):
        # 默认：图片/动图静默处理，识完直接回。
        return os.getenv("MEDIA_ACK_IMAGE", "0").strip().lower() in (
            "1", "true", "yes", "on")
    return v not in ("off", "0", "false", "no", "关")


def _cap(name: str, default: int) -> int:
    return tuning.i(name) or default


def _ttl() -> float:
    return tuning.f("MEDIA_TASK_TTL") or 900.0


def kind_label(kind: str) -> str:
    return _KIND_LABEL.get(str(kind or ""), "消息")


def ack_text(kind: str) -> str:
    return _ACK.get(str(kind or ""), _ACK_DEFAULT)


def set_waker(fn) -> None:
    """注册「任务完成 → 唤醒对话」的回调（chat 插件启动时注入）。"""
    _WAKER["fn"] = fn


def set_song_waker(fn) -> None:
    """注册「翻唱完成 → 唤醒对话」的回调（chat 插件启动时注入）。"""
    _SONG_WAKER["fn"] = fn


async def song_done(bot, event, *, title: str, with_inst: bool,
                    full_ready: bool, quote_mid: str = "",
                    fallback: str = "唱好了。") -> bool:
    """翻唱成品发完后触发一轮唤醒；没注册回调就退到固定短句。"""
    fn = _SONG_WAKER["fn"]
    if fn:
        try:
            return bool(await fn(
                bot, event, title=title, with_inst=with_inst,
                full_ready=full_ready, quote_mid=quote_mid,
                fallback=fallback))
        except Exception:
            pass
    if fallback:
        try:
            await bot.send(event, fallback)
        except Exception:
            pass
    return False


def _active_count(session_key: str = "") -> int:
    n = 0
    for t in _TASKS.values():
        if t["state"] in (STATE_PENDING, STATE_RUNNING):
            if not session_key or t["session_key"] == session_key:
                n += 1
    return n


def _prune() -> None:
    now = time.time()
    ttl = _ttl()
    for tid in list(_ORDER):
        t = _TASKS.get(tid)
        if not t:
            _ORDER.remove(tid)
            continue
        if t["state"] in (STATE_PENDING, STATE_RUNNING):
            if now - t["t0"] > ttl:
                t["state"] = STATE_EXPIRED
                t["why"] = "超时"
                continue
        if t["state"] in (STATE_ANSWERED, STATE_FAILED, STATE_EXPIRED):
            if now - t["t1"] > ttl:
                _TASKS.pop(tid, None)
                _ORDER.remove(tid)
    while len(_ORDER) > MAX_TASKS:
        _TASKS.pop(_ORDER.pop(0), None)


def find_active(session_key: str, mid: str, kind: str = "") -> dict:
    mid = str(mid or "")
    for tid in reversed(_ORDER):
        t = _TASKS.get(tid)
        if not t:
            continue
        if (t["session_key"] == session_key and t["mid"] == mid
                and (not kind or t["kind"] == kind)
                and t["state"] in (STATE_PENDING, STATE_RUNNING,
                                   STATE_DONE, STATE_ANSWERED)):
            return t
    return {}


def create(*, kind: str, session_key: str, mid: str, qq: str = "",
           name: str = "", gid: str = "", brief: str = "",
           req_mid: str = "", event=None, bot=None) -> dict:
    """记一条媒体任务。重复触发返回已有任务；并发超额返回 {}（调用方走旧路）。

    mid     = 被处理的那条媒体消息 id；
    req_mid = 触发处理的请求消息 id（可能同时带引用 + @）；回答时优先引用它。
    """
    if not defer_enabled() or not session_key or not mid:
        return {}
    with _LOCK:
        _prune()
        old = find_active(session_key, mid, kind)
        if old:
            # 同一张图被再次引用时，回答要引最新那条请求（可能带了新的 @）。
            if req_mid:
                old["req_mid"] = str(req_mid)
            return old
        if _active_count() >= _cap("MEDIA_TASK_GLOBAL_CONC", 4):
            return {}
        if _active_count(session_key) >= _cap("MEDIA_TASK_SESSION_CONC", 2):
            return {}
        tid = uuid.uuid4().hex[:12]
        t = {
            "id": tid, "kind": str(kind or ""), "session_key": session_key,
            "mid": str(mid), "req_mid": str(req_mid or mid),
            "qq": str(qq or ""), "name": str(name or ""),
            "gid": str(gid or ""),
            "brief": str(brief or "")[:ROW_CHARS],
            "detail": "", "state": STATE_PENDING, "why": "",
            "sent": False,
            "t0": time.time(), "t1": 0.0, "ack_mid": "", "acked": False,
            "event": event, "bot": bot,
        }
        _TASKS[tid] = t
        _ORDER.append(tid)
        return t


def get(tid: str) -> dict:
    return _TASKS.get(str(tid or "")) or {}


def pending_lines(session_key: str, limit: int = 3) -> list:
    """当前会话还在跑的后台媒体任务，给 prompt 一行「未完成」提醒。

    2026-12-03 真机：卡片音频还在 6KB/s 下载，模型看到 ack 和原请求后
    自己说「复读完了」。这里把真实状态告诉它，禁止提前宣称完成。
    """
    sk = str(session_key or "").strip()
    if not sk:
        return []
    out = []
    with _LOCK:
        _prune()
        for tid in reversed(_ORDER):
            t = _TASKS.get(tid)
            if not t or t.get("session_key") != sk:
                continue
            if t.get("state") not in (STATE_PENDING, STATE_RUNNING):
                continue
            age = max(0, int(time.time() - float(t.get("t0") or time.time())))
            mid = str(t.get("mid") or "")
            out.append(
                f"· {kind_label(t.get('kind'))} #{mid} 还在处理（{age}s），没出成品"
            )
            if len(out) >= max(1, int(limit)):
                break
    return out


def detail_of(session_key: str, mid: str) -> str:
    """给「引用了一条已处理过的媒体」用：按 mid 取缓存摘要。"""
    mid = str(mid or "")
    for tid in reversed(_ORDER):
        t = _TASKS.get(tid)
        if t and t["mid"] == mid and t.get("detail"):
            if not session_key or t["session_key"] == session_key:
                return str(t["detail"])
    return ""


def start(tid: str) -> dict:
    with _LOCK:
        t = _TASKS.get(str(tid or ""))
        if t and t["state"] == STATE_PENDING:
            t["state"] = STATE_RUNNING
        return t or {}


def finish(tid: str, detail: str, *, ok: bool = True, why: str = "") -> dict:
    """skill 处理完调这里：落摘要 → 触发唤醒一轮对话。"""
    fn = None
    with _LOCK:
        t = _TASKS.get(str(tid or ""))
        if not t:
            return {}
        if t["state"] not in (STATE_PENDING, STATE_RUNNING):
            return t
        t["detail"] = str(detail or "")[:DETAIL_MAX]
        t["state"] = STATE_DONE if ok else STATE_FAILED
        t["why"] = str(why or "")
        t["t1"] = time.time()
        if t["state"] == STATE_DONE:
            fn = _WAKER["fn"]
    if fn:
        try:
            import asyncio
            asyncio.get_running_loop().create_task(fn(dict(t)))
        except Exception:
            pass
    return t


def answer(tid: str) -> None:
    """唤醒那一轮真的发出回复后调：标 answered（唤醒轮不会再来第二次）。"""
    with _LOCK:
        t = _TASKS.get(str(tid or ""))
        if t and t["state"] == STATE_DONE:
            t["state"] = STATE_ANSWERED
            t["t1"] = time.time()


def is_answered(session_key: str, mid: str) -> bool:
    mid = str(mid or "")
    for tid in reversed(_ORDER):
        t = _TASKS.get(tid)
        if (t and t["session_key"] == session_key and t["mid"] == mid
                and t["state"] == STATE_ANSWERED):
            return True
    return False


def mark_acked(tid: str, ack_mid: str = "") -> None:
    with _LOCK:
        t = _TASKS.get(str(tid or ""))
        if t:
            t["acked"] = True
            t["ack_mid"] = str(ack_mid or "")


def mark_sent(tid: str) -> None:
    """skill 自己已经把成品发出去了（语音复读）：唤醒轮别再引用同一条。"""
    with _LOCK:
        t = _TASKS.get(str(tid or ""))
        if t:
            t["sent"] = True


def wake_text(task: dict) -> str:
    """唤醒轮给模型的原文：摘要 + 明确的「引用哪条」要求。"""
    t = task or {}
    kind = kind_label(t.get("kind"))
    name = str(t.get("name") or "").strip() or "对方"
    detail = str(t.get("detail") or "").strip()
    if not detail:
        detail = "（这次没处理出有用的内容）"
    mid = str(t.get("mid") or "")
    # 请求消息可能同时带「引用 + @」；引用它才能把两条线一起回，
    # 只引被处理的媒体会丢掉 @/请求语气。
    reply_mid = str(t.get("req_mid") or mid)
    brief = str(t.get("brief") or "")
    _k = str(t.get("kind") or "")
    if _k in ("repeat", "card_audio") and t.get("sent"):
        # 音频已经引用那条消息发出去了，再引一次就是同一条语音被回两遍。
        how = ("【怎么回】复读的语音已经引用那条消息发好了；这一轮只补一句很短的口头话"
               "（得意一下 / 问还要不要再来一句都行），别再用 `<reply:…>` 引用同一条，"
               "也别复述语音内容。")
    elif _k in ("image", "gif"):
        # ⚠️ 2026-12-02 用户：「她回复一张图时会以旁白解释视角来回复，最好直接针对内容回答」。
        #    根因就在下面这句旧文案：「把上面的结果用你自己的话讲给对方」= 让她转述。
        #    真机样本：「猫耳朵、蝴蝶结，还眯着眼被人摸头，配字写着『摸摸笨蛋』」
        #              「双马尾含泪脸红还阿巴阿巴…白衬衫配领带还双手举胸前」
        how = (f"【怎么回】用 `<reply:{reply_mid}>` 引用 {name} 发的那条请求（可能同时带引用和 @），"
               f"**就图里的内容回应**：接梗、吐槽、回答它、说你的反应都行（最多 2 条气泡）。"
               f"⚠️ 不要把画面转述一遍——发色/服装/姿势/构图/谁在做什么，一律不要描述；"
               f"只有 {name} 问的就是「图里是什么」时才回答画面。"
               f"别提前面的旧话题，也别提「后台/处理/系统」这类字眼；"
               f"如果结果里没有有效内容，就直说「这个我没弄明白」。")
    elif _k == "video":
        how = (f"【怎么回】用 `<reply:{reply_mid}>` 引用 {name} 发的那条请求，"
               f"说结论或你的反应（最多 2 条气泡），**不要逐段复述**过程。"
               f"别提前面的旧话题，也别提「后台/处理/系统」这类字眼；"
               f"如果结果里没有有效内容，就直说「这个我没弄明白」。")
    else:
        how = (f"【怎么回】用 `<reply:{reply_mid}>` 引用 {name} 发的那条请求，"
               f"把上面的结果用你自己的话讲给对方（最多 2 条气泡）。"
               f"别提前面的旧话题，也别提「后台/处理/系统」这类字眼；"
               f"如果结果里没有有效内容，就直说「这个我没弄明白」。")
    _lead = (f"你答应看完再回 {name}，现在处理完了"
             if t.get("acked") else "现在处理完了")
    return (
        f"【后台任务结果 · {kind}消息 #{mid}（请求消息 #{reply_mid}）】\n"
        f"{name} 刚才发的那条{kind}"
        + (f"（{brief}）" if brief else "")
        + f"，{_lead}：\n"
        f"{detail}\n\n"
        + how
    )


def render_row(task: dict) -> str:
    """段/现场标签里那一行：`【图片消息·在看】名字：短摘要`（≤ROW_CHARS）。"""
    t = task or {}
    kind = kind_label(t.get("kind"))
    st = {
        STATE_PENDING: "在看", STATE_RUNNING: "在处理",
        STATE_DONE: "处理好了", STATE_ANSWERED: "已回",
        STATE_FAILED: "没弄懂", STATE_EXPIRED: "超时没弄完",
    }.get(t.get("state") or "", "")
    brief = str(t.get("brief") or "").strip()
    tag = f"【{kind}消息" + (f"·{st}" if st else "") + "】"
    return (tag + (brief[:ROW_CHARS] if brief else "")).strip()


def snapshot() -> dict:
    with _LOCK:
        _prune()
        return {
            "defer": "on" if defer_enabled() else "off",
            "total": len(_TASKS),
            "active": _active_count(),
            "tasks": [
                {k: t.get(k) for k in ("id", "kind", "state", "mid",
                                       "name", "brief", "acked")}
                for tid in _ORDER[-20:]
                for t in [_TASKS.get(tid) or {}] if t
            ],
        }
