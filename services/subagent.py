# services/subagent.py
"""子 agent 的降级 + 汇报（2026-12-05，用户要求）。

为什么要有
----------
「每个子 agent 都要有个降级功能：处理失败、或者处理完成之后卡在哪里，
  都要对主 LLM 有个汇报。否则如果某个用户某些子 agent 没部署，
  任务过去之后永远阻塞了。」

原来的三个洞
------------
1. **裸 await**：`result = await handler(args)`。handler 里连算力机 / 画图 / TTS，
   对端没部署、端口没人 listen、或者连接建立了但一直不回 —— 这一轮就永远不返回。
   用户那边看到的是「她不理我」，日志里什么都没有。
2. **失败不可见**：pipeline 的 `stages` 只进 trace；工具失败虽然会回
   【工具失败】，但「超时」这条路根本走不到 except（因为没超时）。
3. **「卡住」和「没部署」长得一样**：都是没有返回，靠人肉看日志才分得清。

这个模块干三件事
----------------
1. `run(name, coro, timeout=)`：**硬超时 + 异常兜底 + 记账**，永远有返回值，
   调用方不用再写 try/except，也不会因为一个子 agent 卡死整轮；
2. `report(name, status, detail)`：失败 / 超时 / 卡住写进「本轮的汇报单」；
3. `render(key)`：把汇报单渲染成 prompt 里的一段
   （「这轮有几件事没办成，别装做成了」），由 `call_llm` 注入；
   `watch_loop()` 每 5 秒扫一遍在跑的子任务，超过 `SUBAGENT_STALL_SEC`
   还在跑的直接判「卡住」，既打日志也写进汇报单。

为什么用 key 而不是全局单例
--------------------------
群里 A、B 同时说话时是两个 worker，汇报单必须各记各的，
否则 A 的画图失败会跑到 B 的 prompt 里，B 会莫名其妙说「我没画出来」。
"""
from __future__ import annotations

import asyncio
import contextvars
import time
from typing import Any

from nonebot import logger

from core import tuning

# 当前会话键（call_llm 进来时 begin(key) 设一次，工具在同一个任务里跑，看得到）
_KEY: contextvars.ContextVar[str] = contextvars.ContextVar("subagent_key", default="")

# key -> [(name, status, detail, ms)]；只留最近 10 条，5 分钟没人动就清
_BUCKETS: dict[str, list] = {}
_BUCKET_AT: dict[str, float] = {}
_BUCKET_TTL = 300.0
_BUCKET_MAX = 10

# 正在跑的子任务：rid -> (name, start_monotonic, key)
_INFLIGHT: dict[int, tuple] = {}
_STALLED: set = set()
_rid = 0


class SubResult:
    """子任务结果：ok=False 时 value 一定是调用方给的 default。"""

    __slots__ = ("ok", "value", "status", "note", "ms")

    def __init__(self, ok: bool, value: Any = None, status: str = "ok",
                 note: str = "", ms: float = 0.0):
        self.ok = ok
        self.value = value
        self.status = status      # ok / 超时 / 失败 / 取消
        self.note = note
        self.ms = ms

    def __bool__(self) -> bool:
        return bool(self.ok)

    def __repr__(self) -> str:
        return f"SubResult(ok={self.ok}, status={self.status}, ms={self.ms:.0f})"


# ============================================================
# 汇报单
# ============================================================
_WATCH_TASK = None


def _ensure_watch() -> None:
    """第一次真的开一轮时才把卡住检测拉起来。

    ⚠️ 不指望 `driver.on_startup` / `on_bot_connect`：真机验证过，容器重启后
    napcat 反向 WS 重连时 on_bot_connect 不一定再触发（12-05 多次重启日志里
    一条「Bot connected」都没有），而「卡住要汇报」只跟有没有活干有关。
    """
    global _WATCH_TASK
    if _WATCH_TASK is not None and not _WATCH_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        _WATCH_TASK = loop.create_task(watch_loop())
        logger.info(f"[SUBAGENT] 卡住检测已启动"
                    f"（超过 {tuning.f('SUBAGENT_STALL_SEC'):.0f}s 记「卡住」）")
    except Exception as e:
        logger.debug(f"[SUBAGENT] 启动失败: {type(e).__name__}: {e}")


def begin(key: str = "") -> None:
    """开一轮：清掉这个会话上一轮的汇报单。"""
    k = str(key or "")
    _KEY.set(k)
    _ensure_watch()
    if not k:
        return
    _BUCKETS.pop(k, None)
    _BUCKET_AT.pop(k, None)


def _cur_key(key: str = "") -> str:
    return str(key or _KEY.get() or "")


def report(key: str, name: str, status: str, detail: str = "",
           ms: float = 0.0) -> None:
    """记一笔。status: 失败 / 超时 / 卡住。"""
    k = _cur_key(key)
    if not k:
        return
    rows = _BUCKETS.setdefault(k, [])
    rows.append((str(name), str(status), str(detail)[:120], float(ms or 0)))
    del rows[:-_BUCKET_MAX]
    _BUCKET_AT[k] = time.time()
    try:
        from services import diag
        diag.emit("subagent", key=k, name=str(name), status=str(status),
                  ms=round(float(ms or 0)), detail=str(detail)[:80])
    except Exception:
        pass


def render(key: str = "") -> str:
    """把这一轮的失败/超时/卡住渲染成 prompt 段；没有就返回空串。"""
    k = _cur_key(key)
    if not k:
        return ""
    rows = _BUCKETS.get(k) or []
    if not rows:
        return ""
    _ICON = {"超时": "⏰", "失败": "✕", "卡住": "🐌", "取消": "✕"}
    lines = ["▍这轮有几件事没办成（子任务汇报，**别装做成了**）"]
    for name, status, detail, ms in rows[-6:]:
        _d = f"：{detail}" if detail else ""
        _ms = f"（{ms / 1000:.1f}s）" if ms >= 100 else ""
        lines.append(f"· {_ICON.get(status, '·')} {name} {status}{_ms}{_d}")
    lines.append("· 没办成的就直说没弄成 / 换个办法，"
                 "**不要**描述一个并不存在的成品，也别把工具调用写法当话发出去。")
    return "\n".join(lines)


def fail_names(key: str = "") -> list:
    """这一轮失败过的子任务名（工具重试判定用）。"""
    k = _cur_key(key)
    return [r[0] for r in (_BUCKETS.get(k) or []) if r[1] != "ok"]


def clear(key: str = "") -> None:
    k = _cur_key(key)
    _BUCKETS.pop(k, None)
    _BUCKET_AT.pop(k, None)


def _gc() -> None:
    now = time.time()
    for k, at in list(_BUCKET_AT.items()):
        if now - at > _BUCKET_TTL:
            _BUCKETS.pop(k, None)
            _BUCKET_AT.pop(k, None)


# ============================================================
# 执行
# ============================================================
async def run(name: str, coro, *, timeout: float | None = None,
              key: str = "", default: Any = None,
              report_ok: bool = False) -> SubResult:
    """跑一个子任务：硬超时 + 异常兜底，永远返回 SubResult，不往外抛。

    ⚠️ 这里**不能**吞掉 CancelledError：整个 worker 被取消时要正常往上抛，
       否则「重启/换会话」时子任务会变成僵尸。
    """
    global _rid
    to = float(timeout if timeout is not None else tuning.f("SUBAGENT_TIMEOUT"))
    k = _cur_key(key)
    t0 = time.monotonic()
    _rid += 1
    rid = _rid
    _INFLIGHT[rid] = (str(name), t0, k)
    try:
        out = await asyncio.wait_for(coro, timeout=max(0.5, to))
        ms = (time.monotonic() - t0) * 1000
        if report_ok:
            report(k, name, "ok", "", ms)
        return SubResult(True, out, "ok", "", ms)
    except asyncio.TimeoutError:
        ms = (time.monotonic() - t0) * 1000
        report(k, name, "超时", f"等了 {to:.0f}s 没返回", ms)
        logger.warning(f"[SUBAGENT] ⏰ {name} 超时 {to:.0f}s（这一轮不再等它）")
        return SubResult(False, default, "超时", f"{to:.0f}s", ms)
    except asyncio.CancelledError:
        report(k, name, "取消", "整个任务被取消", (time.monotonic() - t0) * 1000)
        raise
    except Exception as e:
        ms = (time.monotonic() - t0) * 1000
        note = f"{type(e).__name__}: {e}"
        report(k, name, "失败", note, ms)
        logger.warning(f"[SUBAGENT] ✕ {name} 失败：{note[:160]}")
        return SubResult(False, default, "失败", note, ms)
    finally:
        _INFLIGHT.pop(rid, None)
        _STALLED.discard(rid)


# ============================================================
# 卡住检测（只记账，不杀任务 —— 杀任务会把「刚好慢一点」的成品也杀掉）
# ============================================================
async def watch_loop() -> None:
    """每 5 秒扫一次在跑的子任务；超过 SUBAGENT_STALL_SEC 记「卡住」。"""
    await asyncio.sleep(30)          # 启动阶段插件加载本来就慢，先别报
    while True:
        try:
            await asyncio.sleep(5)
            _gc()
            now = time.monotonic()
            limit = tuning.f("SUBAGENT_STALL_SEC")
            for rid, (name, t0, k) in list(_INFLIGHT.items()):
                el = now - t0
                if el < limit or rid in _STALLED:
                    continue
                _STALLED.add(rid)
                report(k, name, "卡住", f"已跑 {el:.0f}s 还没回", el * 1000)
                logger.warning(f"[SUBAGENT] 🐌 {name} 已跑 {el:.0f}s 还没返回"
                               f"（{k or '未知会话'}）—— 多半是对端没部署/没回")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"[SUBAGENT] watch 异常（忽略）: {type(e).__name__}: {e}")


def inflight() -> list:
    """当前在跑的子任务（自检/诊断用）。"""
    now = time.monotonic()
    return [{"name": n, "sec": round(now - t0, 1), "key": k}
            for (n, t0, k) in list(_INFLIGHT.values())]
