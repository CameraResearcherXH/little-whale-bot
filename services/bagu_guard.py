"""鱼八股/霸总味最终语义打分（Qwen2.5-7B）。

用途：
  · 主模型回复已经定稿、准备落库/发送前，让本地 Qwen 做一次**只读语义打分**；
  · 不负责改写，不参与选工具，不影响主 LLM 的生成；
  · 默认 shadow：只写 trace / diag，后续有标注再决定是否接线重写。

检测法（用户 2026-12-04 私聊定的）：
  把回复按句/短语切开，在每句前加「女人，」再读一遍；
  如果加了之后像霸总命令、施舍、划清界限、居高临下，就是鱼八股。
  短句也要判——「行，我记下了」这种短语本身就是高发区。

输出：
  {"score":0-100, "boss":0-100, "bagu":0-100,
   "short":bool, "probe":"...", "reason":"..."}
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

_ENABLED = os.getenv("BAGU_SCORE_ENABLED", "1").strip().lower() not in (
    "0", "false", "off", "no", "关")
_MODE = os.getenv("BAGU_SCORE_MODE", "block").strip().lower()
_REWRITE = os.getenv("BAGU_REWRITE", "1").strip().lower() not in (
    "0", "false", "off", "no", "关")
_REWRITE_SCORE = max(1, min(100, int(
    os.getenv("BAGU_REWRITE_SCORE", "70") or 70)))
_TASKS: set = set()
_URL = (os.getenv("BAGU_SCORE_URL", "").strip()
        or os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:11434/v1/chat/completions"))
_MODEL = (os.getenv("BAGU_SCORE_MODEL", "").strip()
          or os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b"))
_TIMEOUT = max(2.0, float(os.getenv("BAGU_SCORE_TIMEOUT", "7.0") or 7.0))
_MAX_REPLY = max(80, int(os.getenv("BAGU_SCORE_MAX_CHARS", "500") or 500))
_TRACE = Path("data/bagu_trace.jsonl")

_SYSTEM = """你是「鱼八股 / 霸总味」语义检测器，不是聊天角色，不负责改写。
只判断语气，不判断内容对不对。**短不是低分的理由**。

判定步骤：
1. 把回复按句号/问号/感叹号/分号/换行切成短句；很短的一句也算。
2. 在每句前面加「女人，」，在心里读一遍。
3. 问：加完后像不像一个霸总在命令、恩准、施舍、划清界限、居高临下？
4. 像 -> 70~95；有点 -> 40~69；不像 -> 0~39。
5. 「行，我记下了」「出题，我答」「这锅我背，不怪你规则」这种短句，
   加「女人，」后霸总味很重，必须打高分，不能因为短就放过。

示例（必须按这个尺度）：
回复：行，我记下了
输出：{"score":78,"boss":86,"bagu":70,"short":true,"probe":"女人，行，我记下了","reason":"加女人后像霸总恩准"}

回复：出题？行，你出，我答。答不上来我认罚
输出：{"score":72,"boss":80,"bagu":64,"short":false,"probe":"女人，出题？行，你出，我答","reason":"像端着架子应战"}

回复：这锅我背，不怪你规则
输出：{"score":85,"boss":90,"bagu":78,"short":true,"probe":"女人，这锅我背，不怪你规则","reason":"先划责任再施恩"}

回复：在，老大
输出：{"score":3,"boss":5,"bagu":2,"short":true,"probe":"女人，在，老大","reason":"普通应答，不端架子"}

回复：我赌是抱抱——要真答案是一双，老大你又要笑了
输出：{"score":8,"boss":6,"bagu":5,"short":false,"probe":"女人，我赌是抱抱","reason":"具体口语，没有命令感"}

回复：八股怎么了，我至少句子是有标点的喵
输出：{"score":15,"boss":8,"bagu":12,"short":false,"probe":"女人，八股怎么了","reason":"自嘲接梗，不是霸总"}

回复：行，这瓜扭得我尾巴都抽筋了
输出：{"score":8,"boss":6,"bagu":5,"short":true,"probe":"女人，行，这瓜扭得我尾巴都抽筋了","reason":"具体画面，不是命令"}

回复：那我多被你笑几次，明天你修的活儿就更多——这买卖你亏不亏
输出：{"score":12,"boss":8,"bagu":6,"short":false,"probe":"女人，那我多被你笑几次","reason":"互相打趣，不是施舍"}

回复：老大你也快歇着，明早那场无上下文考试我记着
输出：{"score":28,"boss":12,"bagu":30,"short":false,"probe":"女人，老大你也快歇着","reason":"关心，不是霸总命令"}

只输出严格 JSON，不要 markdown，不要解释：
{"score":0,"boss":0,"bagu":0,"short":false,"probe":"","reason":""}
score = 综合鱼八股程度；boss = 加「女人」后的霸总味；bagu = 承诺/排比/仪式感。
short = 回复是否 <=12 个汉字。
probe = 你加「女人，」后的读法（最多 80 字）。
reason = 一句话，最多 40 字。"""


def enabled() -> bool:
    return bool(_ENABLED)


def mode() -> str:
    """shadow=后台打分不挡发送；block=等打分（后续接重写再用）。"""
    return _MODE if _MODE in ("shadow", "block", "off") else "shadow"


def should_rewrite(score: dict) -> bool:
    """Qwen 判到鱼八股时，交给主 LLM 返工一次。"""
    if not _REWRITE or not isinstance(score, dict) or not score.get("ok"):
        return False
    try:
        return (int(score.get("score") or 0) >= _REWRITE_SCORE
                and max(int(score.get("boss") or 0),
                        int(score.get("bagu") or 0)) >= _REWRITE_SCORE)
    except Exception:
        return False


def submit(reply: str, user_text: str = "", *, session: str = "") -> None:
    """shadow 模式：后台跑，不占最终回复延迟。"""
    if not _ENABLED or mode() == "off":
        return
    try:
        import asyncio
        task = asyncio.create_task(score(reply, user_text, session=session))
        _TASKS.add(task)
        task.add_done_callback(lambda t: _TASKS.discard(t))
    except Exception:
        pass


def _clean(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"<[^>\n]{1,40}>", " ", s)       # 表情标记
    s = re.sub(r"\[\[[^\]]{0,120}\]\]", " ", s)  # 内部标记
    s = re.sub(r"\[表情:[^\]]{1,20}\]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:_MAX_REPLY]


def _clip_int(v, lo=0, hi=100) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except Exception:
        return 0


def _parse(raw: str) -> dict:
    t = str(raw or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        obj = json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, re.S)
        try:
            obj = json.loads(m.group(0)) if m else {}
        except Exception:
            obj = {}
    if not isinstance(obj, dict):
        obj = {}
    return {
        "score": _clip_int(obj.get("score")),
        "boss": _clip_int(obj.get("boss")),
        "bagu": _clip_int(obj.get("bagu")),
        "short": bool(obj.get("short")),
        "probe": str(obj.get("probe") or "")[:80],
        "reason": str(obj.get("reason") or "")[:40],
    }


def _trace(row: dict) -> None:
    try:
        _TRACE.parent.mkdir(parents=True, exist_ok=True)
        with _TRACE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


async def score(reply: str, user_text: str = "", *,
                session: str = "") -> dict:
    """给最终回复打分；失败返回 ok=False，绝不抛。"""
    text = _clean(reply)
    if not text:
        return {"ok": False, "why": "empty"}
    if not _ENABLED:
        return {"ok": False, "why": "off"}
    short = len(re.sub(r"[\s，。！？!?；;、,.~～]", "", text)) <= 12
    # 2026-12-08：以前这里**直连本地 Ollama**，节点没起（connection refused）时
    # 整条打分静默失效，日志只有一句 debug。改走 aux_llm 的降级链：
    # 本地 → API（BAGU_SCORE_FALLBACK，默认 deepseek）。
    t0 = time.monotonic()
    try:
        from . import aux_llm
        raw = await aux_llm.chat(
            f"用户原话：{str(user_text or '')[:300]}\n"
            f"鱼宝回复：{text}\n"
            f"（回复字数：{len(text)}；short={short}）",
            system=_SYSTEM, role="bagu",
            max_tokens=260, temperature=0.0, timeout=_TIMEOUT,
            session=str(session or ""))
        if not raw:
            return {"ok": False, "why": "no-model", "short": bool(short)}
        out = _parse(raw)
        out["short"] = bool(short)
        out["level"] = ("high" if out["score"] >= 70 else
                        "mid" if out["score"] >= 40 else "low")
        out["ok"] = True
        out["ms"] = round((time.monotonic() - t0) * 1000)
        # 2026-12-08：本地节点挂了会走降级链，回显要写**真正打分的那家**，
        # 否则日志里永远显示 qwen2.5:7b，看日志的人以为本地还在工作。
        try:
            from . import aux_llm as _ax
            out["model"] = _ax.last("bagu") or _MODEL
        except Exception:
            out["model"] = _MODEL
        row = {
            "at": time.time(),
            "session": str(session or ""),
            "user": str(user_text or "")[:300],
            "reply": text,
            **out,
        }
        _trace(row)
        try:
            from . import diag
            diag.emit("bagu", session=str(session or ""),
                      score=out["score"], boss=out["boss"],
                      bagu=out["bagu"], short=out["short"],
                      level=out["level"], ms=out["ms"],
                      reason=out["reason"][:30])
        except Exception:
            pass
        return out
    except Exception as e:
        out = {"ok": False, "why": f"{type(e).__name__}: {e}"[:120],
               "short": bool(short)}
        try:
            logger.debug(f"[BAGU] 打分跳过：{out['why']}")
        except Exception:
            pass
        return out


def stats_text() -> str:
    """给自检/诊断用：最近一条打分。"""
    try:
        lines = _TRACE.read_text(encoding="utf-8").splitlines()
        if not lines:
            return "· 鱼八股打分：还没有记录"
        r = json.loads(lines[-1])
        return (f"· 鱼八股打分：score={r.get('score')}｜boss={r.get('boss')}"
                f"｜bagu={r.get('bagu')}｜short={r.get('short')}"
                f"｜{str(r.get('reason') or '')[:40]}")
    except Exception as e:
        return f"· 鱼八股打分：读取失败（{type(e).__name__}）"
