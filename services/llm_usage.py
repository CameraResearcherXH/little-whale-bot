# services/llm_usage.py
"""token 用量归因：按 purpose 统计，回答「哪部分消耗最大 / 最小」。

为什么单独一个模块：
- `services/api_usage.py` 只记了主对话一处（llm.py:3059），
  判读/审核/预检/压缩/表达/挖矿/识图/识曲等辅助调用全都没记，
  所以以前根本回答不了「谁最贵」。
- 这里统一 `record(purpose=...)`，报表按 purpose 聚合，给出 Top/Bottom。

存储：`data/llm_usage.db`（sqlite，WAL），保留 `LLM_USAGE_KEEP_DAYS` 天。
"""
from core import tuning
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

DB_PATH = Path(os.getenv("LLM_USAGE_DB", "data/llm_usage.db"))
KEEP_DAYS = tuning.i("LLM_USAGE_KEEP_DAYS")
DAILY_BUDGET = tuning.f("LLM_DAILY_BUDGET")  # 0 = 不告警

PURPOSES = (
    "chat", "tool_loop", "audit", "preflight", "judge", "conv_state",
    "expression", "profile_miner", "vision", "link_preview", "sticker",
    # 2026-11-27：接话前读气氛（services/atmosphere.py）单独归因，
    # 否则会被并进 other，看不出它到底花了多少。
    "atmosphere",
    "song", "other",
)

_LOCK = threading.Lock()
_INITED = {"done": False}


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(str(DB_PATH), timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    return c


def init() -> None:
    if _INITED["done"]:
        return
    with _LOCK:
        if _INITED["done"]:
            return
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        c = _conn()
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS usage (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ts REAL NOT NULL,
              day TEXT NOT NULL,
              provider TEXT NOT NULL DEFAULT '',
              model TEXT NOT NULL DEFAULT '',
              purpose TEXT NOT NULL DEFAULT 'other',
              prompt INTEGER NOT NULL DEFAULT 0,
              completion INTEGER NOT NULL DEFAULT 0,
              cache_hit INTEGER NOT NULL DEFAULT 0,
              latency_ms INTEGER NOT NULL DEFAULT 0,
              session TEXT NOT NULL DEFAULT '',
              turn_id TEXT NOT NULL DEFAULT '',
              ok INTEGER NOT NULL DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS idx_usage_day ON usage(day, purpose);
            CREATE INDEX IF NOT EXISTS idx_usage_purpose ON usage(purpose, ts);
            CREATE TABLE IF NOT EXISTS quota_notice (
              day TEXT NOT NULL, scope TEXT NOT NULL, key TEXT NOT NULL,
              at REAL NOT NULL, PRIMARY KEY(day, scope, key)
            );
            """
        )
        # 2026-12-02：按群/按人配额需要「这条调用是谁触发的」。
        # 老库没有 qq 列 → 补上（sqlite 的 ALTER 只能加列，够用）。
        try:
            cols = {r[1] for r in c.execute("PRAGMA table_info(usage)")}
            if "qq" not in cols:
                c.execute("ALTER TABLE usage ADD COLUMN qq TEXT NOT NULL DEFAULT ''")
                logger.info("[USAGE] usage 表补 qq 列（按人配额用）")
            c.execute("CREATE INDEX IF NOT EXISTS idx_usage_session "
                      "ON usage(day, session)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_usage_qq ON usage(day, qq)")
        except Exception as e:
            logger.warning(f"[USAGE] 补 qq 列失败（按人配额不可用）: {e}")
        # 保留 KEEP_DAYS 天明细（docstring 一直这么写，但以前没实现，
        # 库会无限增长）。启动时清一次，失败不影响主流程。
        try:
            cutoff = time.time() - max(1, int(KEEP_DAYS)) * 86400
            c.execute("DELETE FROM usage WHERE ts < ?", (cutoff,))
        except Exception:
            pass
        c.commit()
        c.close()
        _INITED["done"] = True


def _price_of(model: str):
    """单个模型的单价（元/百万 token）：{in, cache, out}。

    LLM_PRICES 是 JSON 表，值支持三种写法：
      {"deepseek-flash": {"in": 2, "cache": 0.04, "out": 8}}
      {"deepseek-flash": [2, 8]}        # [输入, 输出]，缓存命中按输入价
      {"deepseek-flash": 2}             # 输入/输出/缓存同价（少见）
    `"*"` 是兜底；没配价格就返回 None，报表只显示 token。
    """
    raw = os.getenv("LLM_PRICES", "").strip()
    if not raw:
        return None
    try:
        table = json.loads(raw)
        p = table.get(str(model or "")) or table.get("*")
        if isinstance(p, (int, float)):
            return {"in": float(p), "cache": float(p), "out": float(p)}
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            return {"in": float(p[0]), "cache": float(p[0]), "out": float(p[1])}
        if isinstance(p, dict):
            _in = float(p.get("in", p.get("input", 0)) or 0)
            _out = float(p.get("out", p.get("output", 0)) or 0)
            _cache = float(p.get("cache", p.get("cache_hit", _in)) or 0)
            return {"in": _in, "cache": _cache, "out": _out}
    except Exception:
        return None
    return None


def _cost_of(model: str, prompt: int, completion: int, cache_hit: int) -> float:
    """按单价算一次调用费用（元）；没配价格返回 0。"""
    p = _price_of(model)
    if not p:
        return 0.0
    hit = max(0, min(int(cache_hit or 0), int(prompt or 0)))
    miss = max(0, int(prompt or 0) - hit)
    return (hit * p["cache"] + miss * p["in"]
            + int(completion or 0) * p["out"]) / 1_000_000.0


def record(*, provider: str = "", model: str = "", purpose: str = "other",
           prompt: int = 0, completion: int = 0, cache_hit: int = 0,
           latency_ms: int = 0, session: str = "", turn_id: str = "",
           qq: str = "", ok: bool = True) -> None:
    try:
        init()
        p = purpose if purpose in PURPOSES else "other"
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        with _LOCK:
            c = _conn()
            c.execute(
                """INSERT INTO usage
                   (ts,day,provider,model,purpose,prompt,completion,cache_hit,
                    latency_ms,session,turn_id,qq,ok)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (now, day, str(provider), str(model), p, int(prompt or 0),
                 int(completion or 0), int(cache_hit or 0), int(latency_ms or 0),
                 str(session), str(turn_id), str(qq), 1 if ok else 0))
            c.commit()
            c.close()
    except Exception:
        pass
    # 2026-11-27：以前 `budget_exceeded()` 写好了却没人调用，
    # 而 help_menu 里写着「超了会在日志告警」—— 属于文档承诺、代码没做。
    # 现在每次记账后顺手看一眼（5 分钟内最多查一次，**只告警不拦请求**）。
    try:
        _maybe_warn_budget()
    except Exception:
        pass


def record_from_response(data, *, purpose: str = "other", provider: str = "",
                         model: str = "", latency_ms: int = 0,
                         session: str = "", turn_id: str = "",
                         qq: str = "") -> None:
    """从 OpenAI 兼容响应里抽 usage（deepseek/xai/glm 都兼容）。"""
    try:
        u = (data or {}).get("usage") or {}
        hit = int(u.get("prompt_cache_hit_tokens") or 0)
        prompt = int(u.get("prompt_tokens") or 0) or hit + int(
            u.get("prompt_cache_miss_tokens") or 0)
        completion = int(u.get("completion_tokens") or 0)
        if prompt or completion:
            record(provider=provider, model=model, purpose=purpose,
                   prompt=prompt, completion=completion, cache_hit=hit,
                   latency_ms=latency_ms, session=session, turn_id=turn_id,
                   qq=qq)
    except Exception:
        pass


def _rows(days: int = 1):
    init()
    since = time.time() - max(1, int(days)) * 86400
    c = _conn()
    rows = c.execute(
        """SELECT purpose, model,
                  count(*) n, sum(prompt) p, sum(completion) c,
                  sum(cache_hit) h, avg(latency_ms) lat
           FROM usage WHERE ts>=? GROUP BY purpose, model""",
        (since,)).fetchall()
    c.close()
    return rows


def snapshot(days: int = 1) -> dict:
    """聚合一次，文本报表和图表共用，避免两套口径。"""
    rows = _rows(days)
    agg = {}
    models = {}
    total_cost = 0.0
    for r in rows:
        d = agg.setdefault(r["purpose"], {"n": 0, "p": 0, "c": 0, "h": 0,
                                          "lat": [], "cost": 0.0})
        d["n"] += r["n"]; d["p"] += r["p"] or 0; d["c"] += r["c"] or 0
        d["h"] += r["h"] or 0; d["lat"].append(r["lat"] or 0)
        m = str(r["model"] or "?")
        md = models.setdefault(m, {"n": 0, "p": 0, "c": 0, "purposes": {},
                                   "cost": 0.0})
        md["n"] += r["n"]; md["p"] += r["p"] or 0; md["c"] += r["c"] or 0
        md["purposes"][r["purpose"]] = md["purposes"].get(r["purpose"], 0) + (r["p"] or 0) + (r["c"] or 0)
        cost = _cost_of(r["model"], r["p"] or 0, r["c"] or 0, r["h"] or 0)
        d["cost"] += cost
        md["cost"] += cost
        total_cost += cost
    total = sum(d["p"] + d["c"] for d in agg.values()) or 1
    order = sorted(agg.items(), key=lambda kv: -(kv[1]["p"] + kv[1]["c"]))
    return {"rows": rows, "agg": agg, "models": models,
            "total": total, "order": order, "cost": total_cost}


def _money(v: float) -> str:
    return "¥%.4f" % float(v or 0.0)


def report_text(days: int = 1) -> str:
    snap = snapshot(days)
    rows = snap["rows"]
    if not rows:
        return "最近 %d 天没有用量记录。" % days
    models = snap["models"]
    total = snap["total"]
    order = snap["order"]
    cost = float(snap.get("cost") or 0.0)
    lines = ["▍token 用量（最近 %d 天）" % days,
             "总 token：%d" % total
             + ("｜约 %s" % _money(cost) if cost > 0 else "")]
    for purpose, d in order:
        tok = d["p"] + d["c"]
        pct = tok / total * 100
        cache = (d["h"] / d["p"] * 100) if d["p"] else 0
        lines.append("· %-14s %7d（%4.1f%%）｜prompt %d / completion %d"
                     "｜缓存命中 %.0f%%｜平均 %.0fms"
                     % (purpose, tok, pct, d["p"], d["c"], cache,
                        sum(d["lat"]) / max(1, len(d["lat"])))
                     + ("｜约 %s" % _money(d["cost"]) if d["cost"] > 0 else ""))
    # 按模型拆开：三方判读 / 审核用的是独立模型，只看 purpose 会以为「没记到」
    if models:
        lines.append("按模型：")
        for m, d in sorted(models.items(), key=lambda kv: -(kv[1]["p"] + kv[1]["c"]))[:8]:
            tops = "、".join("%s:%d" % (k, v) for k, v in
                             sorted(d["purposes"].items(), key=lambda kv: -kv[1])[:3])
            lines.append("  · %-22s %7d（%s）%s" % (
                m[:22], d["p"] + d["c"], tops,
                "｜约 %s" % _money(d["cost"]) if d["cost"] > 0 else ""))
    top = order[:5]
    bottom = order[-5:][::-1]
    lines.append("最贵 Top5：" + "、".join(
        "%s(%d)" % (k, v["p"] + v["c"]) for k, v in top))
    lines.append("最省 Bottom5：" + "、".join(
        "%s(%d)" % (k, v["p"] + v["c"]) for k, v in bottom))
    if DAILY_BUDGET > 0:
        today = time.strftime("%Y-%m-%d")
        init()
        c = _conn()
        r = c.execute("SELECT sum(prompt+completion) FROM usage WHERE day=?",
                      (today,)).fetchone()
        c.close()
        used = int(r[0] or 0)
        lines.append("今日预算：%d / %d（%.0f%%）"
                     % (used, DAILY_BUDGET, used / DAILY_BUDGET * 100))
    return "\n".join(lines)


def today_used() -> int:
    """今天已用 token 总量（prompt+completion）。"""
    try:
        init()
        c = _conn()
        r = c.execute("SELECT sum(prompt+completion) FROM usage WHERE day=?",
                      (time.strftime("%Y-%m-%d"),)).fetchone()
        c.close()
        return int(r[0] or 0)
    except Exception:
        return 0


def by_session(days: int = 1) -> list:
    """[(session, tokens)]，按 token 降序 —— 图表「按群用量」用。

    session 形如 `group_100000016` / `private_100000012`；
    只有主对话/判读/气氛这类带 session 的调用会出现在这里（见 token-quota-design §2）。
    """
    try:
        init()
        since = time.time() - max(1, int(days)) * 86400
        c = _conn()
        rows = c.execute(
            "SELECT session, sum(prompt+completion) t FROM usage "
            "WHERE ts>=? AND session!='' GROUP BY session ORDER BY t DESC",
            (since,)).fetchall()
        c.close()
        return [(str(r["session"]), int(r["t"] or 0)) for r in rows]
    except Exception:
        return []


def used_today_for(*, session: str = "", qq: str = "") -> int:
    """今天某个会话（群/私聊）或某个人用了多少 token。

    2026-12-02：按群/按人配额用。
      · session 形如 `group_100000016` / `private_100000012`；
      · qq 是触发这次调用的人。
    注意：目前只有**主对话**（chat / tool_loop）记了 qq，
    判读/审核这类辅助调用记了 session 但没记 qq —— 所以「按人」只覆盖主对话，
    「按群」能覆盖到带 session 的辅助调用。
    """
    if not session and not qq:
        return 0
    try:
        init()
        c = _conn()
        day = time.strftime("%Y-%m-%d")
        if qq:
            r = c.execute(
                "SELECT sum(prompt+completion) FROM usage WHERE day=? AND qq=?",
                (day, str(qq))).fetchone()
        else:
            r = c.execute(
                "SELECT sum(prompt+completion) FROM usage WHERE day=? AND session=?",
                (day, str(session))).fetchone()
        c.close()
        return int(r[0] or 0)
    except Exception:
        return 0


def budget_exceeded() -> bool:
    """今天是否已超 `LLM_DAILY_BUDGET`（0 = 不设预算）。"""
    if DAILY_BUDGET <= 0:
        return False
    return today_used() >= DAILY_BUDGET


_BUDGET_WARN_AT = 0.0
_BUDGET_WARN_STEP = 300.0      # 同一进程最多每 5 分钟告警一次


def _maybe_warn_budget() -> None:
    """超日预算 → 日志告警（节流；不拦请求，拦请求会让聊天突然不吭声）。"""
    global _BUDGET_WARN_AT
    if DAILY_BUDGET <= 0:
        return
    now = time.time()
    if now - _BUDGET_WARN_AT < _BUDGET_WARN_STEP:
        return
    _BUDGET_WARN_AT = now
    if not budget_exceeded():
        return
    used = today_used()
    logger.warning(
        f"[USAGE] 今日 token 预算已超：{used} / {int(DAILY_BUDGET)}"
        f"（{used / max(1.0, DAILY_BUDGET) * 100:.0f}%）"
        f"｜LLM_DAILY_BUDGET 只告警不拦请求")


def status_text() -> str:
    return report_text(1)
