"""LLM 日预算刹车（2026-11-27 用户要求）。

用户原话：
  「每日告警 200w token，接近超过的时候她就提前说今天休息啦，然后后续就暂时不消耗了。」

四个档位（`state()`）：
  off  —— `LLM_DAILY_BUDGET<=0`：不刹车（默认）
  ok   —— 用量 < 软阈值（`LLM_BUDGET_SOFT_RATIO`，默认 0.9）
  soft —— 到软阈值：**照常回**，但 prompt 里加一句「今天快没额度了，这轮说完就说要休息」
  rest —— 到硬阈值（100%）：主聊天不调模型；每个会话当天第一次回一句固定话术，之后静默

为什么分两档：一刀切会让群里突然没反应，像机器人坏了；
先在 soft 阶段让她自己说出来，到 rest 才硬停，体感是「她累了去睡了」。

生效日期：`LLM_BUDGET_START_DATE=YYYY-MM-DD`（可选）。
  设成明天 = 今天不刹车 —— 避免「当天已经用超了，一上线就闭嘴」。
  留空 = 立即生效。

状态落 `data/budget_notice.json`（按自然日，跨重启有效）：
  {"day": "2026-11-28", "rest": ["group_123", ...], "soft": ["group_123", ...]}
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from core import tuning

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

SOFT_RATIO = tuning.f("LLM_BUDGET_SOFT_RATIO")
STATE_FILE = Path(os.getenv("BUDGET_STATE_FILE", "data/budget_notice.json"))
# `/tokenadd` 追加的当日额度（{"day": "...", "extra": N}，跨重启有效）
EXTRA_FILE = Path(os.getenv("BUDGET_EXTRA_FILE", "data/budget_extra.json"))
# 按群 / 按人的每日额度（2026-12-02 用户）：
#   {"groups": {"100000016": 2000000}, "users": {"100000012": 200000}}
# `/tokenadd 群号 1000000` 写这里（覆盖，不是累加）。
QUOTA_FILE = Path(os.getenv("BUDGET_QUOTA_FILE", "data/budget_quota.json"))
# 默认额度（2026-12-02 用户）：「每天每个群和人默认用量 100w，可以单独增加。」
#   LLM_QUOTA_DEFAULT=1000000
#   · 群/人没单独设置 → 用这个默认值；
#   · `/tokenadd 群号 0` = 恢复默认；`-1` = 不限；
#   · 设 0（写进文件）= 不限（给脚本/手工改文件用）。
DEFAULT_QUOTA = max(0.0, float(os.getenv("LLM_QUOTA_DEFAULT", "1000000") or 0))
# 固定话术：`{used}` / `{limit}` / `{pct}` 会被替换
REST_TEXT = os.getenv(
    "LLM_BUDGET_REST_TEXT",
    "今天先休息啦～今天的额度用完了（{used}/{limit} tokens），明天再陪你聊。",
).strip()

_DONE = {"day": "", "rest": [], "soft": []}


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _start_date() -> str:
    return str(os.getenv("LLM_BUDGET_START_DATE", "") or "").strip()


def effective() -> bool:
    """今天是否真的启用刹车（`LLM_BUDGET_START_DATE` 之前一律不刹）。"""
    start = _start_date()
    if not start:
        return True
    return _today() >= start


def base_limit() -> float:
    """`.env` 里的基础日预算（LLM_DAILY_BUDGET）。"""
    try:
        return float(tuning.f("LLM_DAILY_BUDGET") or 0.0)
    except Exception:
        return 0.0


def extra() -> float:
    """今天通过 `/tokenadd` 追加的额度（按自然日，跨重启有效）。"""
    try:
        if not EXTRA_FILE.exists():
            return 0.0
        d = json.loads(EXTRA_FILE.read_text(encoding="utf-8") or "{}")
        if str(d.get("day") or "") != _today():
            return 0.0
        return max(0.0, float(d.get("extra") or 0.0))
    except Exception:
        return 0.0


def limit() -> float:
    """当日总预算 = 基础值 + `/tokenadd` 追加值。"""
    base = base_limit()
    if base <= 0:
        return 0.0
    return base + extra()


def add(n: float) -> float:
    """`/tokenadd N`：给今天加 N 额度（可为负），返回新的总预算。"""
    day = _today()
    cur = extra()
    new = max(0.0, cur + float(n or 0))
    try:
        EXTRA_FILE.parent.mkdir(parents=True, exist_ok=True)
        EXTRA_FILE.write_text(
            json.dumps({"day": day, "extra": new}, ensure_ascii=False),
            encoding="utf-8")
        logger.info(f"[BUDGET] /tokenadd {n:+.0f} → 今日追加额度 {new:.0f}"
                    f"（总预算 {limit():.0f}）")
    except Exception as e:
        logger.warning(f"[BUDGET] 写额度失败: {type(e).__name__}: {e}")
    return limit()


def used() -> int:
    try:
        from . import llm_usage
        return int(llm_usage.today_used())
    except Exception:
        return 0


def ratio() -> float:
    lim = limit()
    if lim <= 0:
        return 0.0
    return used() / lim


def state() -> str:
    """off / ok / soft / rest。"""
    lim = limit()
    if lim <= 0 or not effective():
        return "off"
    r = ratio()
    if r >= 1.0:
        return "rest"
    if r >= max(0.1, float(SOFT_RATIO or 0.9)):
        return "soft"
    return "ok"


def soft_hint() -> str:
    """soft 档塞进 prompt 的一句（短，别占预算）。"""
    return ("▍今天快没额度了：这轮聊完就主动说一句「今天先休息啦」，"
            "别再开新话题、别长篇大论。")


def notice_line() -> str:
    """rest 档的固定话术（不经过模型，0 token）。"""
    lim = limit()
    try:
        pct = f"{ratio() * 100:.0f}%"
    except Exception:
        pct = "?"
    try:
        return str(REST_TEXT).format(used=used(), limit=int(lim), pct=pct)
    except Exception:
        return str(REST_TEXT)


def _load() -> None:
    """按天重置「今天已经通知过谁」。支持任意 kind（rest/soft/quota_group/quota_user）。"""
    day = _today()
    if _DONE.get("day") == day:
        return
    _DONE.clear()
    _DONE["day"] = day
    _DONE["rest"] = []
    _DONE["soft"] = []
    try:
        if STATE_FILE.exists():
            d = json.loads(STATE_FILE.read_text(encoding="utf-8") or "{}")
            if str(d.get("day") or "") == day:
                for k, v in d.items():
                    if k == "day" or not isinstance(v, list):
                        continue
                    _DONE[k] = [str(x) for x in v]
    except Exception:
        pass


def _save() -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(
            json.dumps(_DONE, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def claim(kind: str, key: str) -> bool:
    """这个会话今天第一次进入 `kind` 档 → True（只该说一次）。

    `kind` = "rest"（额度用完的通知）或 "soft"（快用完的提醒）。
    """
    _load()
    k = str(key or "")
    bucket = _DONE.setdefault(kind, [])
    if k in bucket:
        return False
    bucket.append(k)
    if len(bucket) > 500:
        del bucket[:-500]
    _save()
    return True


# ================= 按群 / 按人的每日额度（2026-12-02）=================
def _quota_load() -> dict:
    try:
        if QUOTA_FILE.exists():
            d = json.loads(QUOTA_FILE.read_text(encoding="utf-8") or "{}")
            if isinstance(d, dict):
                return {"groups": dict(d.get("groups") or {}),
                        "users": dict(d.get("users") or {})}
    except Exception:
        pass
    return {"groups": {}, "users": {}}


def _quota_save(d: dict) -> None:
    try:
        QUOTA_FILE.parent.mkdir(parents=True, exist_ok=True)
        QUOTA_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    except Exception as e:
        logger.warning(f"[BUDGET] 写群/人额度失败: {type(e).__name__}: {e}")


def _quota_raw(scope: str, key: str):
    """文件里显式设置的值；没设置返回 None（→ 用 DEFAULT_QUOTA）。"""
    d = _quota_load()
    bucket = "groups" if str(scope) == "group" else "users"
    b = d.get(bucket) or {}
    k = str(key or "").strip()
    if not k or k not in b:
        return None
    try:
        return max(0.0, float(b[k]))
    except Exception:
        return None


def set_quota(scope: str, key: str, tokens: float) -> float:
    """设置某个群 / 某个人的每日额度（覆盖）。

    tokens > 0  → 设为这个数
    tokens == 0 → 删掉自定义，回到默认（LLM_QUOTA_DEFAULT，默认 100w）
    tokens < 0  → 写 0 = 不限（永远不刹车）
    """
    d = _quota_load()
    bucket = "groups" if str(scope) == "group" else "users"
    k = str(key or "").strip()
    if not k:
        return 0.0
    n = float(tokens or 0)
    if n > 0:
        d[bucket][k] = int(n)
    elif n < 0:
        d[bucket][k] = 0          # 显式 0 = 不限
    else:
        d[bucket].pop(k, None)    # 回默认
    _quota_save(d)
    label = ("不限" if n < 0 else ("默认 %.0f" % DEFAULT_QUOTA if n == 0 else int(n)))
    logger.info(f"[BUDGET] 额度设置 {bucket}/{k} = {label}")
    return max(0.0, n)


def get_quota(scope: str, key: str) -> float:
    """这个群 / 这个人今天的额度。未单独设置 → DEFAULT_QUOTA（默认 100w）。"""
    raw = _quota_raw(scope, key)
    return DEFAULT_QUOTA if raw is None else raw


def all_quotas() -> dict:
    return _quota_load()


def _gid_of(session: str) -> str:
    k = str(session or "")
    return k[len("group_"):] if k.startswith("group_") else ""


# ---------- 主人 / 白名单（2026-12-02）----------
def _owner() -> str:
    """主人 QQ。多级兜底：access（nonebot 已初始化时）→ driver → env。

    2026-12-02：`access.OWNER_QQ` 是模块导入时算的一次，若导入早于 nonebot
    driver 初始化会为空 → 主人豁免失效。这里每次都重新取，并兜底解析 SUPERUSERS。
    """
    try:
        from . import access
        o = str(access.OWNER_QQ or "").strip()
        if o:
            return o
    except Exception:
        pass
    try:
        from nonebot import get_driver
        supers = get_driver().config.superusers
        if supers:
            return str(next(iter(supers))).strip()
    except Exception:
        pass
    o = os.getenv("OWNER_QQ", "").strip()
    if o:
        return o
    raw = (os.getenv("SUPERUSERS", "") or "").strip()
    if raw:
        try:
            import json as _j
            arr = _j.loads(raw)
            if isinstance(arr, list) and arr:
                return str(arr[0]).strip()
        except Exception:
            for x in raw.strip("[]").split(","):
                x = x.strip().strip("\"'")
                if x:
                    return x
    return ""


def _is_owner(qq: str) -> bool:
    o = _owner()
    return bool(o) and str(qq or "").strip() == o


def whitelist(scope: str) -> set:
    """`.env` 白名单：群 = ALLOWED_GROUPS，人 = ALLOWED_PRIVATE。"""
    key = "ALLOWED_GROUPS" if str(scope) == "group" else "ALLOWED_PRIVATE"
    return {x.strip() for x in (os.getenv(key, "") or "").split(",") if x.strip()}


def in_whitelist(scope: str, key: str) -> bool:
    """群 / 人是否在白名单里；主人永远算在内。"""
    k = str(key or "").strip()
    if not k:
        return False
    if str(scope) == "user" and _is_owner(k):
        return True
    return k in whitelist(scope)


def scope_state(session: str = "", qq: str = "") -> dict:
    """这个群 / 这个人今天到哪一档。

    返回最严重的一档：群额度 → 个人额度 → 全局。
    `{"state": "off|ok|soft|rest", "scope": "group|user|global|", "key": "",
      "used": 0, "limit": 0}`
    """
    from . import llm_usage as _lu
    # 主人不限额（2026-12-02 用户：「主人也不限制，但用量也要被统计」）。
    # 这里只影响刹车；用量统计在 llm_usage 里照常按 qq/session 记。
    if qq and _is_owner(qq):
        return {"state": "off", "scope": "owner", "key": str(qq),
                "used": int(_lu.used_today_for(qq=str(qq))), "limit": 0}
    best = {"state": "off", "scope": "", "key": "", "used": 0, "limit": 0}
    rank = {"off": 0, "ok": 1, "soft": 2, "rest": 3}

    def _consider(scope, key, used, limit):
        nonlocal best
        if limit <= 0:
            return
        r = used / max(1.0, limit)
        st = "rest" if r >= 1.0 else ("soft" if r >= max(0.1, float(SOFT_RATIO or 0.9)) else "ok")
        if rank[st] > rank[best["state"]]:
            best = {"state": st, "scope": scope, "key": str(key),
                    "used": int(used), "limit": int(limit)}

    gid = _gid_of(session)
    if gid:
        q = get_quota("group", gid)
        if q > 0:
            _consider("group", gid, _lu.used_today_for(session=session), q)
    if qq:
        q = get_quota("user", qq)
        if q > 0:
            _consider("user", qq, _lu.used_today_for(qq=qq), q)
    # 全局（老逻辑）最后兜底
    lim = limit()
    if lim > 0:
        _consider("global", "", used(), lim)
    return best


_NOTIFIER = {"fn": None}


def set_notifier(fn) -> None:
    """注册「额度用尽通知主人」的发送器（chat 插件启动时注入）。

    签名：fn(text: str) → 可为协程；失败绝不能影响主流程。
    """
    _NOTIFIER["fn"] = fn


def notify_quota(session: str, qq: str, st: dict) -> bool:
    """额度用尽 → **只通知主人**（每 scope+key 每天一次）。返回是否真发了。"""
    if not st or st.get("state") != "rest":
        return False
    scope = str(st.get("scope") or "")
    key = str(st.get("key") or "")
    if scope == "user" and _is_owner(key):
        return False          # 主人不限额，也就不存在「用尽」
    if not claim(f"quota_{scope}", key):
        return False
    try:
        from . import access
        owner = str(access.OWNER_QQ or "")
    except Exception:
        owner = ""
    who = {"group": f"群 {key}", "user": f"人 {key}",
           "global": "全局"}.get(scope, scope)
    text = (f"【额度】{who} 今日 token 用完了："
            f"{int(st.get('used') or 0)} / {int(st.get('limit') or 0)}"
            f"｜{time.strftime('%m-%d %H:%M')}｜该范围内已停止回复（群里不会提示）")
    fn = _NOTIFIER.get("fn")
    if fn:
        try:
            import asyncio
            import inspect
            r = fn(text)
            if inspect.isawaitable(r):
                try:
                    asyncio.get_running_loop().create_task(r)
                except RuntimeError:
                    pass
        except Exception as e:
            logger.warning(f"[BUDGET] 通知主人失败: {type(e).__name__}: {e}")
    logger.warning(f"[BUDGET] 额度用尽 → 已通知主人（owner={owner[-4:] or '未配置'}）：{text}")
    return True


def quota_text(session: str = "", qq: str = "", is_owner: bool = False) -> str:
    """`/token` 的输出：全局 + 本群 + 自己（主人可看全部）。"""
    from . import llm_usage as _lu
    d = _quota_load()
    gid = _gid_of(session)
    lines = [f"▍token 额度（{_today()}）"]
    if DEFAULT_QUOTA > 0:
        lines.append(f"· 默认：白名单内每个群 / 每个人 {int(DEFAULT_QUOTA)} tokens/天"
                     f"（主人不限，但用量照常统计）")
        lines.append("· 用尽会私聊主人提醒；群里不提示")

    def _row(label, used, limit, explicit=None):
        if explicit is False and DEFAULT_QUOTA > 0:
            tag = "默认"
        else:
            tag = ""
        if limit <= 0:
            return f"· {label}：已用 {used}｜不限"
        pct = used / max(1.0, limit) * 100
        tail = f"（{pct:.0f}%）" + (f"｜{tag}" if tag else "")
        return f"· {label}：已用 {used} / {int(limit)}{tail}"

    gl = limit()
    lines.append(_row("全局", used(), gl))
    if gid:
        lines.append(_row(f"本群 {gid}", _lu.used_today_for(session=session),
                          get_quota("group", gid),
                          explicit=_quota_raw("group", gid) is not None))
    if qq:
        _me_owner = _is_owner(qq)
        lines.append(_row("你自己" + ("（主人，不限）" if _me_owner else ""),
                          _lu.used_today_for(qq=qq),
                          0 if _me_owner else get_quota("user", qq),
                          explicit=_quota_raw("user", qq) is not None))
    if is_owner:
        gs = d.get("groups") or {}
        us = d.get("users") or {}
        if gs:
            lines.append("群额度：")
            for k, v in sorted(gs.items(), key=lambda kv: -float(kv[1]))[:10]:
                _u = _lu.used_today_for(session=f"group_{k}")
                lines.append(f"  · {k}：{_u} / {int(float(v))}"
                             f"（{_u / max(1.0, float(v)) * 100:.0f}%）")
        if us:
            lines.append("个人额度：")
            for k, v in sorted(us.items(), key=lambda kv: -float(kv[1]))[:10]:
                _u2 = _lu.used_today_for(qq=k)
                lines.append(f"  · {k}：{_u2} / {int(float(v))}"
                             f"（{_u2 / max(1.0, float(v)) * 100:.0f}%）")
        # 没单独设置也能看到今天谁在用（默认额度也生效）
        try:
            rows = _lu.by_session(days=1)[:8]
        except Exception:
            rows = []
        if rows:
            lines.append("今日用量 Top：")
            for _s, _t in rows:
                _label = _s
                if _s.startswith("group_"):
                    _g = _s[len("group_"):]
                    _label = f"群 {_g}（额度 {int(get_quota('group', _g))}）"
                elif _s.startswith("private_"):
                    _label = f"私聊 {_s[len('private_'):]}"
                lines.append(f"  · {_label}：{_t}")
        lines.append("设置：/tokenadd 群号 1000000｜/tokenadd 人 QQ 200000｜"
                     "/tokenadd 群号 0 回默认｜-1 不限")
    return "\n".join(lines)


def status_text() -> str:
    """给 `/测函数 用量` 附带一行。"""
    lim = limit()
    _q = (f"｜群/人默认 {int(DEFAULT_QUOTA)}/天" if DEFAULT_QUOTA > 0 else "")
    if lim <= 0:
        return "· 日预算：没设（LLM_DAILY_BUDGET=0，不刹车）" + _q
    _ex = extra()
    return (f"· 日预算：{used()} / {int(lim)}（{ratio() * 100:.0f}%）"
            + (f"｜其中追加 {int(_ex)}" if _ex > 0 else "")
            + f"｜档位 {state()}｜生效日 {_start_date() or '立即'}")
