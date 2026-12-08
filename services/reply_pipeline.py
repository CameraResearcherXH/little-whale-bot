# services/reply_pipeline.py
"""回复前的「动态取数」流水线（2026-11-24 用户重构要求）。

用户原话：
  「默认固定拿到的内容只有 人设卡 + tool + 标签处理后的上下文 + 档案里你叫他什么。
   拿到要接话的那句消息之后：
     · 要用工具（唱歌等）→ 直接调工具；
     · 回复类 → 先取心情值/当前状态/那件事的心理状态 →
       对方档案 + 好感词 + 印象最深的一件事 →
       心情 LLM 对这段话的总结 → 用总结去查记忆 → 用总结去查图书馆
       （图书馆是语料库，里面的你我他不是现在的你我他，仅供参考）→
       看这条消息 id 是否已经回过 → 综合回复。」

设计：
  · 每一步都**独立降级**：超时/异常只丢那一步，不影响回复；
  · 总耗时预算 `PIPELINE_BUDGET`（默认 7s），到点就带着已拿到的部分走；
  · 产出是一段紧凑文本（`render()`），由 llm.call_llm 作为最高 recency 的数据块注入，
    同时主 prompt 不再重复注入 心情/好感/记忆目录/图书馆/白月光。
  · **每一块的第一行都是「▍块名｜≤30 字说明」**，方便 /测函数 模板 一眼对照；
  · 每一步都在 `stages` 里留状态（✓ / 数字 / — / ×异常），
    `/测函数 流水线` 直接能看到「到底哪一步没拿到」。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import Counter, deque
from pathlib import Path

from core import tuning
from . import perf_stats, ctx_budget, diag, rag_query as _rq, subagent

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

# 2026-12-04 模板 v3：状态/档案/称呼/风格合成一段「准备怎么回」；
# 记忆/档案库/图书馆不再预装，交给模型按需查。回滚：PROMPT_V3=0。
PROMPT_V3 = os.getenv("PROMPT_V3", "1").strip().lower() not in (
    "0", "false", "off", "no", "关")

BUDGET = tuning.f("PIPELINE_BUDGET")
STATS: dict = {"runs": 0, "stage_ms": {}, "last": {}}

# p95 周报（DESIGN §8：stages 记 ms/状态；每周看 p95，只优化最慢一块）
_STAGE_SAMPLES = max(30, tuning.i("PIPE_STAGE_SAMPLES"))
METRICS_ON = bool(tuning.i("PIPE_METRICS"))
METRICS_FILE = Path(os.getenv("PIPE_METRICS_FILE", "data/metrics/pipeline_stages.jsonl"))
# 指标文件按轮追加；超过 8MB 只留最近 5000 行，避免一年后变成巨型文件。
METRICS_MAX_BYTES = 8 * 1024 * 1024
METRICS_KEEP_LINES = 5000
STAGE_SAMPLES: dict = {}          # name -> deque[ms]
_TURN_MS: dict = {}               # 当前这一轮各步耗时


def _pct(xs, q: float) -> float:
    """分位数（最近邻法；样本少时也不会越界）。"""
    vals = sorted(float(x) for x in (xs or []) if x is not None)
    if not vals:
        return 0.0
    k = min(len(vals) - 1, max(0, int(round((len(vals) - 1) * float(q)))))
    return vals[k]


def p95_of(name: str) -> float:
    return _pct(list(STAGE_SAMPLES.get(name) or []), 0.95)


def _write_turn_metrics(session_key: str, stages: dict, cost: float) -> None:
    if not METRICS_ON or not _TURN_MS:
        return
    try:
        METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": time.time(),
            "session": str(session_key or ""),
            "cost_ms": round(float(cost or 0) * 1000, 1),
            "stages": {k: round(float(v), 1) for k, v in _TURN_MS.items()},
            "status": dict(stages or {}),
        }
        with METRICS_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            if METRICS_FILE.stat().st_size > METRICS_MAX_BYTES:
                lines = METRICS_FILE.read_text(
                    encoding="utf-8", errors="ignore").splitlines()
                METRICS_FILE.write_text(
                    "\n".join(lines[-METRICS_KEEP_LINES:]) + "\n",
                    encoding="utf-8")
        except Exception:
            pass
    except Exception as e:
        logger.debug(f"[PIPE] 写 p95 指标失败: {type(e).__name__}: {e}")

# 每一步的小标题（≤30 字，用户 2026-11-24：每块要有清晰总结，方便检查）
SUMMARY = {
    "气氛": "谁在难过 · 整体氛围 · 接话注意",
    "称呼": "固定区已给，这里再钉一句",
    "状态": "心情值 · 当前状态 · 那件事的心理",
    "档案": "称呼 · 身份 · 好感 · 印象最深的事",
    "总结": "判读模型：这句在接哪句、到底在说什么",
    "这句的意思": "谐音/错别字：只给你自己看，别复述、别纠正",
    "梗百科": "本地梗库命中：先接梗，别科普",
    "复读": "同一句被刷屏，别当成人多意见",
    "记忆": "按这句话检索到的旧事",
    "档案库": "30 天以前的旧事（只她自己能查）",
    "图书馆": "外部语料/书，人称仅供参考",
    "已回": "这条回过没有，别回第二遍",
    "白月光": "借他习惯的说话方式，不做他",
}
# 打印顺序（也是 /测函数 流水线 的顺序）
STAGE_ORDER = ("气氛", "梗百科", "复读", "称呼", "状态", "档案", "人物", "总结", "这句的意思",
               "记忆", "档案库", "图书馆", "已回", "白月光")
# 单独一个块标题：/看模板 里一眼能认出「这是流水线取回来的数据」，
# 而不是混在人格/规矩/历史里找（用户 2026-11-24）。
PIPE_HEADER = "▍PIPELINE｜回复前动态取数（优先参考，别复述块名；某步失败只丢那步）"


def _hdr(name: str) -> str:
    return f"▍{name}｜{SUMMARY.get(name, '')}".rstrip("｜")


_VIS_MARK = ("[图片识别结果]", "[视频解析结果]",
             "【图片识别结果】", "【视频解析结果】")


def split_summary(raw: str) -> tuple:
    """把「事实摘要｜检索词：绷不住了」拆成 (摘要, 检索词)。

    2026-12-02 理解层：`mood_judge.summarize` 在同一次调用里顺带给谐音/错别字的
    规范写法（不额外花钱），这里拆出来：
      · 摘要 → 「▍总结」块（和以前一样）
      · 检索词 → 只喂检索 + 「▍这句的意思」私有块，**不进总结、不进记忆正文**
    """
    s = str(raw or "").strip()
    if not s:
        return "", ""
    parts = re.split(r"[｜|]?\s*检索词\s*[:：]\s*", s, maxsplit=1)
    head = parts[0].strip(" ｜|")
    hint = (parts[1] if len(parts) > 1 else "").strip(" 。，,｜|")
    if hint in ("-", "—", "无", "none", "None", "空", "没有"):
        hint = ""
    if len(hint) > 12:          # 太长的一定不是词
        hint = ""
    return (head or s), hint


def only_shells(text: str) -> bool:
    """剥完视觉报告后是不是只剩「名字：」「（这一段群聊共 N 条…）」这类空壳。

    ⚠️ 不能用「字数 < 4」判：短句（「冲鸭！」「在吗」）只有两三个字，
    那样会被当成媒体 → 又跳过总结 → 记忆标题退回原话（2026-12-01 踩过）。
    """
    for ln in str(text or "").split("\n"):
        ln = re.sub(r"^\s*\d+[.、]\s*", "", ln).strip()
        if not ln or ln.startswith("（"):
            continue
        body = re.sub(r"^[^：:]{0,24}[：:]\s*", "", ln).strip()
        if body:
            return False
    return True


def strip_visual_blocks(text: str) -> str:
    """去掉视觉报告行，只留文字对话。

    2026-12-01：以前只要段里有**任何一条**带图，整段都被判成「媒体」→
    跳过总结 → 记忆的目录标题只能退回原话（用户：「记忆目录好像还是对话」）。
    现在剥掉报告行，只要还剩文字就照常总结。
    """
    out = []
    for ln in str(text or "").split("\n"):
        if any(m in ln for m in _VIS_MARK):
            head = ln
            for m in _VIS_MARK:
                head = head.split(m)[0]
            if head.strip():
                out.append(head.rstrip())
            continue
        out.append(ln)
    return "\n".join(out)


# 记忆「旧背景」补位：主路命中太少（题面短）时才多查一路 —— 用上一段的
# 压缩 brief（总结 + 她回了什么）当检索词。结果只作背景，标注「别主动提」。
# ---------- 记忆召回补充（2026-12-02）----------
# 真机：谐音梗题问了 5 次都答错。长 query 把 BM25 分数稀释，正确答案
# （「强扭的瓜不甜（补天）」只含「补天」一个词）被挤出前 4，召回的全是
# 她之前答错的「五彩石」。这里用高频 bigram 补一路，再让「纠正句」优先。
_FIX_RE = re.compile(
    r"不对|错了|错啦|正确答案|答案是|其实是|应该是|是因为"
    r"|因为.{0,12}(不甜|补天)")
_STOP_BIGRAM = {"什么", "怎么", "时候", "的是", "用的", "一个", "这个",
                "那个", "下一", "一题", "是不", "不是", "可以", "我们",
                "你还", "记得", "告诉", "说说"}


def _top_terms(text: str, k: int = 2) -> list:
    """取 query 里出现频次最高的 2 字词（长 query 的补充召回用）。

    优先「重复出现的词」（谐音梗题里「补天」会出现两次），没有再按顺序补。
    """
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", str(text or ""))
    grams = [s[i:i + 2] for i in range(max(0, len(s) - 1))]
    c = Counter(w for w in grams if w not in _STOP_BIGRAM)
    k = max(1, int(k))
    out = [w for w, n in c.most_common() if n >= 2][:k]
    if len(out) < k:
        out += [w for w, _ in c.most_common() if w not in out][:k - len(out)]
    return out


def _merge_hits(primary: list, extra: list) -> list:
    seen, out = set(), []
    for h in list(primary or []) + list(extra or []):
        key = str(h.get("id") or "") or str(h.get("text") or "")[:60]
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out


def _rank_hits(hits: list, terms: list) -> list:
    """纠正句（不对/错了/正确答案）优先，其次按关键词重合度。"""
    def _key(h):
        # 只用正文：summary 是 LLM 概括，可能把两条话题混在一起
        # （真机：伊甸园那条 summary 混进了「女娲补天」，把正确答案挤掉）。
        t = str(h.get("text") or h.get("text_full") or "")
        fix = 1 if _FIX_RE.search(t) else 0
        overlap = sum(1 for w in terms if w and w in t)
        return (-fix, -overlap)
    return sorted(list(hits or []), key=_key)


def _hit_brief(h: dict) -> dict:
    """检索命中 → 诊断用短记录（/测函数 检索 只看关键字段）。"""
    try:
        score = round(float(h.get("score") or 0.0), 2)
    except Exception:
        score = 0.0
    return {
        "id": str(h.get("id") or "")[:8],
        "s": score,
        "who": str(h.get("about_qq") or "")[-6:],
        "emo": str(h.get("emotion_mark") or ""),
        "ago": str(h.get("ago") or ""),
        "title": str(h.get("summary") or h.get("title") or "")[:40],
        "bg": bool(h.get("bg")),
        "fb": bool(h.get("fallback")),
    }


BG_TRIGGER = 2
BG_HITS = 2


def merge_background(primary, extra, cap=BG_HITS, trigger=BG_TRIGGER) -> list:
    """主路结果在前；只有主路不足 trigger 条时才从 extra 补，标 bg=True。

    trigger=0 表示调用方已自行判定（流水线按「真实命中」计数，而非总条数）。
    """
    out = list(primary or [])
    if int(trigger or 0) > 0 and len(out) >= int(trigger):
        return out
    seen = {str(h.get("id")) for h in out}
    added = 0
    for h in extra or []:
        _id = str(h.get("id") or "")
        if not _id or _id in seen:
            continue
        g = dict(h)
        g["bg"] = True
        out.append(g)
        seen.add(_id)
        added += 1
        if added >= max(0, int(cap)):
            break
    return out


# 只留「明确在提旧事 / 追问事实」的词；「那个 / 什么 / 怎么 / 知道」在闲聊里
# 太常见，留着会让图书馆几乎每轮都触发（2026-11-25 真机日志实锤）。
_LIB_QUESTION_HINTS = (
    "记得", "之前", "上次", "以前", "曾经", "说过", "还记得", "那件事", "后来",
    "是不是", "有没有", "为什么", "为啥", "谁说的", "多少钱",
    # 2026-11-26：**明确的时间回溯词**也算（结构信号，不是猜语义）。
    # 本地角色脑只管近 30 天，提到这些词就该去翻归档。
    "上周", "上上周", "上个星期", "上个月", "去年", "前天", "大前天", "昨天",
    "那次", "当年", "小时候",
)


def _want_library(text: str) -> bool:
    """这条消息值不值得花 5~14s 查图书馆（久远归档）。

    RAG 一次要 5~14s。2026-11-25 修正：旧版「命中『那个/什么/怎么』或 ≥12 字」就查，
    真机日志里几乎每条消息都触发（图书馆 1 命中/每轮），既拖慢流水线又往 prompt 里
    塞无关事实。现在只认「明确提旧事 / 真在问事」两种。
    """
    t = str(text or "").strip()
    if len(t) < 4:
        return False
    if any(k in t for k in _LIB_QUESTION_HINTS):
        return True
    # 问句 + 具体疑问词才查；纯陈述句不查
    if ("？" in t or "?" in t) and any(
            k in t for k in ("谁", "什么", "怎么", "哪", "多少", "吗", "呢")):
        return True
    return False


def _mark(name: str, t0: float) -> None:
    ms = (time.monotonic() - t0) * 1000
    d = STATS["stage_ms"].setdefault(name, {"n": 0, "ms": 0.0})
    d["n"] += 1
    d["ms"] = (d["ms"] * (d["n"] - 1) + ms) / d["n"]
    STAGE_SAMPLES.setdefault(name, deque(maxlen=_STAGE_SAMPLES)).append(ms)
    _TURN_MS[name] = ms


async def _step(name: str, coro, timeout: float, default=None):
    """跑一步，超时/异常返回 default（并记录耗时）。

    2026-12-05：超时/失败也写进 `subagent` 的汇报单 —— 以前只进 trace，
    主 LLM 看不到，于是「检索超时」和「检索没结果」对她来说是同一件事，
    她会当成「没查到」直接编。
    """
    t0 = time.monotonic()
    try:
        out = await asyncio.wait_for(coro, timeout=max(0.2, timeout))
        return out if out is not None else default
    except asyncio.TimeoutError:
        subagent.report("", name, "超时", f"{timeout:.0f}s 没回来",
                        (time.monotonic() - t0) * 1000)
        return default
    except Exception as e:
        logger.debug(f"[PIPE] {name} 跳过（{type(e).__name__}: {e}）")
        subagent.report("", name, "失败", f"{type(e).__name__}: {e}",
                        (time.monotonic() - t0) * 1000)
        return default
    finally:
        _mark(name, t0)


def _v3_now_block(intent: dict, summary: str = "", addressed: bool = False,
                  quote: str = "") -> str:
    """v3：把气氛 + 总结压成「现在大家在聊」，只留判断，不铺长段。"""
    d = intent or {}
    # 2026-12-08：这块原来叫「▍概要·当前」，和上面那条「▍概要」（长窗总结）
    # 撞名 —— 同一份 prompt 里两个「概要」说的不是一回事，模型会混着用。
    # 它其实是「这一句要什么 / 该不该接」的判读，改名。
    lines = ["▍这一句的判读（要不要接、要什么）"]
    topic = str(d.get("topic") or "").strip()
    mood = str(d.get("mood") or "").strip()
    others = str(d.get("others") or "").strip()
    tip = str(d.get("tip") or "").strip()
    asks = str(d.get("asks") or "").strip()
    kind = str(d.get("kind") or "").strip()
    nr = str(d.get("need_reply") or "").strip().lower()
    why = str(d.get("why") or "").strip()
    if topic:
        lines.append(f"· 在聊：{topic[:60]}" + (f"；整体{mood}" if mood else ""))
    if others:
        lines.append(f"· 其他人：{others[:60]}")
    if asks:
        lines.append(f"· 这句要什么：{asks[:60]}")
    if addressed:
        lines.append("· 接不接：该接（这段有在叫你，必须回；不许 stay_silent）")
    elif nr:
        _nr = {"yes": "该接", "no": "不必接", "unsure": "拿不准"}.get(nr, nr)
        lines.append(f"· 接不接：{_nr}" + (f"（{why[:30]}）" if why else ""))
    if kind:
        lines.append(f"· 意图：{kind}")
    if tip:
        lines.append(f"· 接话注意：{tip[:50]}")
    if quote:
        lines.append(f"· 引用候选（硬逻辑）：{quote[:100]}")
    if summary:
        lines.append(f"· 这句在接：{summary[:80]}")
    lines.append(
        "· 想确认具体是谁说的、事情怎么发生的：看「当前段」和「原话」；"
        "不够就 [[HISTORY|20]] 翻更久。别把话题安到错的人身上。")
    return "\n".join(lines)


def _v3_style(intent: dict) -> str:
    """v3：按场景只选一种回复方式，不把候选全列出来。"""
    kind = str((intent or {}).get("kind") or "").strip().lower()
    if kind in ("vent", "comfort"):
        return "温柔、软一点、别讲道理"
    if kind in ("meme", "tease"):
        return "短一点、顺着梗接"
    if kind == "praise":
        return "可爱、嘴硬一点"
    if kind == "ask":
        return "直接答、别绕"
    return "随口接一句"


# 2026-12-08 真机（群 100000016「真的不要吗」）：她回「要什么呀，话说一半」。
# 根因：「准备怎么回」里写着
#   晗雨落刚说「（上面每一条都要照顾到；答不了就直说「这个我还真不知道」，别装没看见。）」
# —— 那是 segments.py 自己拼在段尾的**规则**，被 `_v3_target_line` 当成对方原话取了。
# 传进来的 text 是整个「当前段」（head + 消息行 + tail），最后一行永远是规则。
_INSTR_LINE = re.compile(
    r"^(（|【必须回应|·|⚠️|带「|带⭐|\*\*|这一轮|号写错|引用了|「引用)")


def _v3_target_line(text: str) -> str:
    """抠出当前这条真正在回的那句：优先引用锚点，其次最后一条**消息行**。"""
    try:
        from .context.anchor import quote_candidate
        qc = quote_candidate(text)
        if qc.get("text"):
            return str(qc["text"])[:60].strip()
    except Exception:
        pass
    ls = [x.strip() for x in str(text or "").splitlines() if x.strip()]
    # 去掉段尾那段规则/提示（我们自己的话，不是任何群友说的）
    ls = [x for x in ls if not _INSTR_LINE.match(x)]
    if not ls:
        return ""
    s = ls[-1]
    s = re.sub(r"^\[[^\]]+\]\s*", "", s)
    s = re.sub(r"^⭐?\s*#\d+\s*", "", s)
    s = re.sub(r"^[^：:]{1,50}[：:]\s*", "", s)
    return s[:60].strip()


def _v3_brief(*, state: str, profile: str, call: str, intent: dict,
               summary: str, target_name: str, text: str,
               addr: str = "") -> str:
    """v3：把状态/档案/称呼/风格写成一段「准备怎么回」。"""
    st = str(state or "")
    pf = str(profile or "")
    mood = ""
    residue = ""
    for ln in st.splitlines():
        s = ln.strip().lstrip("·").strip()
        if s.startswith("心情是") and not mood:
            mood = re.sub(r"（.*?）", "", s[len("心情是"):]).strip()
        elif ("还没散" in s or "心里还压着" in s) and not residue:
            residue = re.sub(r"^[^：:]*[：:]\s*", "", s).strip()
    # 关系：优先档案里的「好感词」
    relation = ""
    for ln in pf.splitlines():
        s = ln.strip().lstrip("·").strip()
        if s.startswith("你对他的好感") or s.startswith("你对她的好感"):
            relation = re.sub(r"^[^：:]*[：:]\s*", "", s).strip()
            break
    if not relation:
        for ln in pf.splitlines():
            s = ln.strip().lstrip("·").strip()
            if s.startswith("你俩") or s.startswith("关系"):
                relation = re.sub(r"^[^：:]*[：:]\s*", "", s).strip()
                break
    tname = str(target_name or "").strip()
    if not tname and call:
        m = re.search(r"你叫他[：:]\s*(\S+)", call)
        tname = m.group(1) if m else ""
    tname = tname or "对方"
    tline = _v3_target_line(text)
    try:
        from .context.anchor import quote_candidate
        _qc = quote_candidate(text)
        _has_quote = bool(_qc.get("text"))
    except Exception:
        _has_quote = False
    ev = str((intent or {}).get("topic") or "").strip() or str(summary or "").strip()

    lines = ["▍准备怎么回"]
    s1 = f"我现在心情{mood or '平常'}"
    if ev:
        s1 += f"，{ev[:50]}"
    if residue:
        s1 += f"，{residue[:50]}"
    lines.append(s1 + "。")

    s2 = f"这次准备回{tname}。"
    if tline:
        if _has_quote:
            s2 += f"{tname}引用候选是「{tline}」；结合正文决定先回哪条；"
        else:
            s2 += f"{tname}刚说「{tline}」；"
            # 2026-12-08 真机：「真的不要吗」→ 她回「要什么呀，话说一半」。
            # 短句没头没尾时，明确告诉她去上面几条里找它在接什么，
            # 而不是反过来问对方「你要什么」。
            # 数长度前先去掉 @某人(号) —— 「真的不要吗 @大肥鱼(100000010)」
            # 实际只有 5 个字，不去掉会被当成 20 字的长句。
            _core = re.sub(r"@\S+", "", tline)
            if len(re.sub(r"\s", "", _core)) <= 10:
                s2 += ("这句很短、没头没尾 → **先看上面最近 2~3 条它在接什么**，"
                       "接着那件事回，别反问「你要什么」。")
    if relation:
        s2 += f"我和{tname}是{relation}。"
    else:
        s2 += f"我和{tname}还算熟。"
    # 2026-12-08 真机：来当新娘 @余念安「帮抽一张塔罗牌」，系统判定「不是你」，
    # 但她照样当成在叫自己，还 @ 了来当新娘、把大安安的牌安错人。
    # 收件人明确是别人时，必须在这一段里说破 —— 只写在「人称」块里她读不到。
    if addr and "不是你" in addr:
        _to = re.search(r"→\s*([^（(，,。]{1,12})", addr)
        _who = _to.group(1).strip() if _to else "别人"
        s2 += (f"⚠️ 但这条**不是对你说的**，是{tname}对{_who}说的 → "
               f"别当成在叫你；真要插一句，别用「你」，也别 @ 错人。")
    lines.append(s2)

    lines.append("根据「之前大家在聊」「现在大家在聊」，以及对方刚说的话——")
    lines.append("我要不要去找下记忆和图书馆，查下搜索引擎，要不要用工具，"
                 "要不要翻人物关系档案？要不要翻翻历史消息（[[HISTORY|20]]）？")
    lines.append("是查一下参考，还是直接回复呢？如果要查，就拿到结果再回；不查就直接回。")
    # 2026-12-08 用户：「图 / 视频 / 转发卡片 / 链接卡片，能看则看，
    # 需要下载就下载到本地看，这本来也属于一轮工具轮。」
    _t = str(text or "")
    _has_media = any(k in _t for k in (
        "[图片", "[图]", "[视频", "图片消息", "视频消息", "卡片", "转发",
        "b23.tv", "douyin", "http://", "https://"))
    if _has_media:
        lines.append(
            f"这条带了图/视频/卡片/链接：先取到内容再回（图 → look_image；"
            f"视频 → video_summary；链接 → open_link），别凭标题或封面猜。")
    lines.append(f"我想用「{_v3_style(intent)}」的方式回{tname}。")
    return "\n".join(lines)


async def build(
    *,
    session_key: str,
    gid: str = "",
    text: str = "",
    speaker_qq: str = "",
    speaker_name: str = "",
    reply_target_qq: str = "",
    reply_target_name: str = "",
    addressed: bool = False,
    seg_mids=(),
    replied_mids=(),
    moon_target_qq: str = "",
) -> dict:
    """跑完整流水线，返回 {text, stages, summary, replied, cost}。"""
    # 2026-12-03：软表达「叫我宝宝吧 / 以后都叫宝宝就行了」不靠模型自觉写
    # [[CALL]]；这里先确定性落库，后面的 ▍称呼 块就能用上新名字。
    try:
        from . import callname as _cn_learn
        _learned = _cn_learn.learn_from_text(
            str(text or ""), str(speaker_qq or ""), str(gid or ""))
        if _learned:
            logger.info(f"[PIPE] 学到称呼：{speaker_qq} ← 「{_learned}」")
    except Exception as e:
        logger.debug(f"[PIPE] 称呼学习失败: {type(e).__name__}: {e}")

    t_all = time.monotonic()
    STATS["runs"] = int(STATS.get("runs") or 0) + 1
    _TURN_MS.clear()
    blocks: list = []
    stages: dict = {}
    deadline = t_all + max(1.0, BUDGET)
    # 诊断：这一轮到底拆了什么词、各通道召回了什么。
    # 只记元数据（关键词/ID/分数/标题），不记全文；/测函数 检索 直接看这份。
    trace: dict = {"queries": {}, "memory": {}, "library": {}, "archive": {},
                   "candidates": {}, "blocks": []}
    try:
        from .context.anchor import quote_candidate as _qc0
        _qc_init = _qc0(text) or {}
        if _qc_init.get("text"):
            trace["candidates"]["anchor"] = {
                "score": float(_qc_init.get("score") or 0.0),
                "reason": str(_qc_init.get("reason") or ""),
                "text": str(_qc_init.get("text") or "")[:60],
            }
    except Exception:
        pass

    # 2026-12-04：她准备回谁。默认退回最后说话人；聊天层会传 reply_target。
    _target_qq = str(reply_target_qq or speaker_qq or "").strip()
    _target_name = str(reply_target_name or speaker_name or "").strip()
    # 2026-12-08 真机：同一个人在群里有两个名字 —— 群聊现场写「来当新娘」，
    # 「准备怎么回」写「林穗岁」（档案昵称），模型以为是两个人，@ 也 @ 串。
    # 回复对象 == 说话人时，一律用说话人那条消息上的名字（群名片）。
    if speaker_name and _target_qq and str(_target_qq) == str(speaker_qq or ""):
        _target_name = str(speaker_name).strip()
    _brief_state = ""
    _brief_profile = ""
    _brief_call = ""
    _brief_atmo = {}
    _brief_summary = ""

    def left() -> float:
        return max(0.2, deadline - time.monotonic())

    def fail(name: str, e: BaseException) -> None:
        """失败也要留痕：不然「没拿到」和「没跑」看起来一样。"""
        stages[name] = f"×{type(e).__name__}"
        logger.debug(f"[PIPE] {name} 失败：{type(e).__name__}: {e}")
        # 2026-12-05：失败要报给主 LLM（她才知道这块是缺的，别当成查到了）
        subagent.report("", name, "失败", f"{type(e).__name__}: {e}")

    # ---------- ⓪ 读气氛（接话前先知道谁在难过；和 ①~③ 并行） ----------
    # 用户 2026-11-26：「群友气氛很压抑，有个人在哭，他忽然进来哈哈哈的」。
    # 所以每次接话前先读最近 8 句标签语，拿到「谁在难过 / 整体氛围 / 接话注意」。
    # ⚠️ 只作提示，不改心情/好感；心情唯一来源仍是她的 THINK。
    _atmo = None
    _atmo_task = None
    _atmo_timeout = 4.0
    _atmo_msgs = 8
    _intent: dict = {}
    if gid:
        try:
            from . import atmosphere as _atmo
            _atmo_timeout = float(_atmo.TIMEOUT)
            _atmo_msgs = int(_atmo.MSGS)
            if _atmo.enabled():
                # 2026-11-27：① 把「当前这句」也给它（否则 need_reply 判的是
                # 历史最后一句，不是她要回的那条）；② 把 replied_mids 传下去，
                # 8 行历史里才会出现〔已回〕。
                _atmo_task = asyncio.create_task(
                    _atmo.read(gid, exclude_mids=seg_mids,
                               replied_mids=replied_mids,
                               text=str(text or "")))
        except Exception as e:
            logger.debug(f"[PIPE] 气氛启动失败: {type(e).__name__}: {e}")

    # ---------- ① 称呼（固定区已经给了，这里补一句硬约定） ----------
    try:
        from . import callname
        _c = callname.render(_target_qq, gid, _target_name).strip()
        # callname.render 自带「▍你俩的称呼」标题；再套一层 _hdr 就是两个标题
        # （真机 17:54 的 prompt 抓到）。去掉它那一行，保留流水线的块标题。
        if _c.startswith("▍"):
            _c = "\n".join(_c.splitlines()[1:]).strip()
        if _c:
            _brief_call = _c
            if not PROMPT_V3:
                blocks.append(_hdr("称呼") + "\n" + _c)
            stages["称呼"] = "✓"
        else:
            stages["称呼"] = "—"
    except Exception as e:
        fail("称呼", e)

    # ---------- ② 心情值 + 当前状态 + 那件事的心理状态 ----------
    # 用 mood.status_block：它一次给全「心情词 / 数值 / 刚才那下 / 心里话 /
    # 峰值事件 + 当时的心理 / 群聊总结 / 对他的好感走势」。
    # 拿不到就退到最小的一行数值 —— 保证「此刻状态」这一块永远在。
    try:
        from . import mood
        _body = str(mood.status_block(session_key, speaker_qq=_target_qq) or "").strip()
        # 去掉结尾那段 chat_switch 操作说明（固定区 ▍02b 已经有，别重复）
        _body = _body.split("\n（这些不用说出来")[0].strip()
        # 「刚刚群里在聊」prompt 末尾还会单独给一条【最近这段在聊什么】，
        # 这里去掉，避免同一段总结在一份 prompt 里出现两遍。
        _body = "\n".join(
            ln for ln in _body.splitlines()
            if not ln.strip().startswith("· 刚刚群里在聊")).strip()
        if not _body:
            _m = mood.get_mood(session_key) or {}
            _v = float(_m.get("value") or 0.0)
            _lb = str(_m.get("label") or "").strip()
            _body = f"· 心情值 {_v:+.0f}（-100~100，只影响语气浓淡）"
            if _lb:
                _body += f"\n· 我自己写的感觉：{_lb}"
        _body = ctx_budget.observe("state", _body, source=session_key)
        _brief_state = _body[:460]
        if not PROMPT_V3:
            blocks.append(_hdr("状态") + "\n" + _brief_state)
        stages["状态"] = "✓"
    except Exception as e:
        fail("状态", e)
        # 连 mood 模块都挂了，也给她一句中性状态，别整块消失
        _brief_state = "· 心情值 +0（暂时读不到，按平常语气说话）"
        if not PROMPT_V3:
            blocks.append(_hdr("状态") + "\n" + _brief_state)

    # ---------- ③ 对方档案 + 好感词 + 印象最深的一件事 + 他的白月光 ----------
    try:
        from . import profiles
        try:
            from . import callname
            _nm = (callname.user_call_of(
                _target_qq, gid, fallback=_target_name or _target_qq)
                or profiles.call_of(_target_qq, _target_name or _target_qq, gid)
                or _target_name)
        except Exception:
            _nm = (profiles.call_of(_target_qq, _target_name or _target_qq, gid)
                   or _target_name)
        _p = profiles.get_profile(_target_qq) or {}
        _bond = ""
        try:
            _bond = profiles.get_bond_word(_target_qq) or ""
        except Exception:
            _bond = ""
        _lines = [f"· 你叫他：{_nm}"]
        for _k, _t in (("identity", "他是谁"), ("personality", "性格"),
                       ("depth_note", "相处备注")):
            _v = str(_p.get(_k) or "").strip()
            if _v:
                _lines.append(f"· {_t}：{_v[:60]}")
        if _bond:
            _lines.append(f"· 你对他的好感：{_bond}")
        # 2026-11-25：这里以前再调一次 memory_v2.recall 取「印象最深的事」，
        # 和下面的「记忆」块重复。现在改读档案自己的 bond.notes（已按 |Δ| 过滤过），
        # 档案只放「大波动」的事，记忆块负责细节。
        _top = ""
        try:
            _b = profiles.get_bond(_target_qq) or {}
            _notes = [n for n in (_b.get("notes") or [])
                      if str(n.get("text") or "").strip()]
            if _notes:
                _best = max(_notes, key=lambda n: (abs(float(n.get("delta") or 0)),
                                                   float(n.get("weight") or 0),
                                                   float(n.get("at") or 0)))
                _d = max(0.0, time.time() - float(_best.get("at") or 0))
                _ago = (f"{int(_d // 60)} 分钟前" if _d < 3600 else
                        f"{int(_d // 3600)} 小时前" if _d < 86400 else
                        f"{int(_d // 86400)} 天前")
                _top = f"{str(_best.get('text') or '')[:40]}（{_ago}）"
                _lines.append(f"· 你俩印象最深的一件事：{_top}")
        except Exception:
            pass
        # 🌙 白月光是谁：写进「这个人」块（用户 2026-11-24：
        #    「白月光是谁以及风格并没有写到档案里」）。
        _moon_who = ""
        try:
            from . import white_moon
            _wn = str(white_moon.profile_note(_target_qq, gid) or "").strip()
            if _wn:
                _moon_who = _wn.replace("· 白月光：", "· 他的白月光：", 1)
                if "还没统计出来" in _moon_who:
                    _moon_who = "· 他的白月光：还没统计出来（他 @/引用谁最多就会记）"
                _lines.append(_moon_who)
        except Exception:
            pass
        _brief_profile = "\n".join(_lines)
        if not PROMPT_V3:
            blocks.append(_hdr("档案") + "\n" + _brief_profile)
        stages["档案"] = "✓"
    except Exception as e:
        fail("档案", e)

    # ---------- ③b 人物事实（design §1.2：「X是谁/把X@出来」硬查，防编造） ----------
    try:
        from . import person_facts
        _pf = person_facts.render(str(text or ""), gid=gid, speaker_qq=speaker_qq)
        if _pf:
            blocks.append(_hdr("人物事实") + "\n" + _pf)
            stages["人物"] = "✓"
    except Exception as e:
        fail("人物", e)

    # 收「气氛」：它从 ⓪ 就发出去了，和 ①②③ 并行；这里只等结果（最多 ATMO_TIMEOUT）。
    # 放在 blocks 最前面：接话前先读气氛，别等正文写完才想起来「刚才有人在哭」。
    if _atmo_task is not None:
        try:
            _at = await _step(
                "气氛", _atmo_task,
                min(_atmo_timeout, left()), default={}) or {}
            if _at:
                _intent = dict(_at)
                _brief_atmo = dict(_at)
                diag.emit("atmo", gid=gid, need=_atmo.need_reply_of(_at),
                          why=str(_at.get("why") or ""),
                          kw=list(_at.get("keywords") or [])[:8],
                          qs=_atmo.queries_of(_at))
                if not PROMPT_V3:
                    blocks.insert(0, _atmo.render(_at, n=_atmo_msgs))
                stages["气氛"] = "✓"
            else:
                stages["气氛"] = "—"
        except Exception as e:
            fail("气氛", e)

    # ---------- ③c 梗百科（本地词典，零模型） ----------
    # 2026-12-03 用户：意图理解层每次把名词扫梗检测，避免被谐音/黑话拖错。
    try:
        from . import memewiki
        _mw = memewiki.render(
            str(text or ""), kind=str((_intent or {}).get("kind") or ""))
        try:
            _mh = memewiki.scan(
                str(text or ""), kind=str((_intent or {}).get("kind") or ""))
            trace["candidates"]["meme"] = [
                {
                    "title": str(h.get("title") or "")[:40],
                    "match": str(h.get("match") or ""),
                    "score": round(float(h.get("match_score") or 0.0), 2),
                }
                for h in _mh[:5]
            ]
        except Exception:
            pass
        if _mw:
            blocks.append(_hdr("梗百科") + "\n" + _mw)
            stages["梗百科"] = "✓"
    except Exception as e:
        fail("梗百科", e)

    # ---------- ⓪-b 复读（2026-12-02，零模型调用） ----------
    # 真机：同一句被 4 个人刷屏。她若接话，会把 4 条当成 4 个人的共同意见；
    # 而且那句带骂人词。这里只加一行提示，不改任何状态。
    try:
        if gid:
            from . import group_scene as _gs_rep
            _rep_txt, _rep_n = _gs_rep.repeat_of(gid, 10)
            if _rep_n >= 3:
                _rep_line = (
                    _hdr("复读")
                    + f"\n· 「{_rep_txt[:24]}」被 {_rep_n} 条消息重复"
                    + "\n· 这是复读刷屏，**不是多少人一起这么说**；别跟着复述、"
                      "别顺着里面的话骂人，想接就接这个「在复读」本身"
                )
                if blocks:
                    blocks.insert(1, _rep_line)
                else:
                    blocks.append(_rep_line)
                stages["复读"] = f"×{_rep_n}"
    except Exception as e:
        logger.debug(f"[PIPE] 复读检测失败: {type(e).__name__}: {e}")

    # ---------- ④ 总结 + 图书馆：并行启动 ----------
    summary = ""
    _sum_hint = ""      # 摘要顺带给的「检索词」（谐音/错字的规范写法，理解层用）
    # ⚠️ 2026-11-24：图片/视频的 text 里带着完整视觉报告（[图片识别结果]…），
    # 再让总结 LLM 压一遍，会把「画面描述」重新塞回 prompt —— 她就会先描述图再回答。
    # 2026-12-01 修：不再「有图就整段不总结」，改成**先剥掉报告行**，
    #   只要还剩文字就正常总结（否则段里一条图会把整轮的摘要/目录标题都废掉）。
    _txt_s = strip_visual_blocks(str(text or ""))
    _is_media = (
        _txt_s.strip() in ("", "[图片]", "[表情]", "[视频]")
        or only_shells(_txt_s)
    )
    # 图书馆（RAG v3）实测 5~14s：串在总结后面就必然超时（以前写死 2.5s，
    # 结果「图书馆=0」10/10）。这里先发出去，跟总结/记忆并行，最后再收。
    _lib_task = None
    _lib_seed = ""
    # 意图层给的检索词（2026-11-27）：它比「总结」更贴最后一句要问的东西。
    _qs: dict = {}
    try:
        if _atmo is not None and _intent:
            _qs = _atmo.queries_of(_intent)
    except Exception:
        _qs = {}
    trace["queries"] = {str(k): str(v)[:120] for k, v in (_qs or {}).items()}
    try:
        from . import agent_client as _ac0
        _lib_seed = _qs.get("library") or _rq.compact(
            (f"{speaker_name or '对方'} 图片" if _is_media else _txt_s),
            summary)
        # 只对「像在问事/提旧事」的消息查图书馆；纯插科打诨不花这 5~14s。
        # 意图层明确给了 library 检索词 → 也算「在问事」。
        # 门控看原文/总结，不看 compact 后的 seed：seed 会去掉「上次/之前」，
        # 拿它判「是不是问旧事」会把图书馆整条路关掉（2026-12-04 实测）。
        if (not PROMPT_V3) and (
                _want_library(_txt_s or text) or _want_library(summary)
                or _qs.get("library")):
            from . import config as _cfg
            if _cfg.power_on("library"):
                _lib_task = asyncio.create_task(
                    _ac0.recall(_lib_seed, speaker_qq=speaker_qq,
                                recent_ctx=[], gid=str(gid or "")))
    except Exception:
        _lib_task = None

    if _is_media:
        stages["总结"] = "—(媒体，不总结画面)"
    else:
        try:
            from . import mood_judge
            # 只喂当前一句会把「身高 192」猜成「192 关」——必须带上最近聊天，
            # 让判读先判断「这句在接哪句」。用户 2026-11-24 真机踩过。
            _ctx4 = []
            if gid:
                try:
                    from . import group_scene
                    _ctx4 = group_scene.history_lines(
                        gid, 10, width=140, exclude_mids=seg_mids)
                    # 审核 LLM 已经有一份「这段在聊什么」的滚动总结，先当背景给它，
                    # 避免只看到最后几条时把「192」这种数字接错话题。
                    _sm4 = (group_scene.snapshot(gid).get("summary") or {}).get("text") or ""
                    if _sm4:
                        _ctx4 = [f"（之前群里在聊：{str(_sm4)[:120]}）"] + _ctx4
                except Exception:
                    _ctx4 = []
            # 2026-12-02 用户：「前文也应该有前文的标签和摘要啊，等于她拉了就是上帝视角看了」。
            # 每段的 `brief`（流水线总结｜她回了什么）一直存着，但只被拿去补检索词，
            # 从没喂给摘要 —— 摘要只能对着裸文本猜，于是把上下文话题当成了当前句。
            # 这里把最近 3 段结论塞到最前面（加工过的结论优先于裸文本）。
            try:
                from . import segments as _seg4
                _bfs4 = [str(r.get("brief") or "").strip()
                         for r in _seg4.recent_processed(session_key, 3)]
                _bfs4 = [b for b in _bfs4 if b]
                if _bfs4:
                    _ctx4 = (["（前文摘要，已经加工过的结论；用它理解指代，别复述）"
                              + "；".join(_bfs4[-3:])] + list(_ctx4))
            except Exception as _be:
                logger.debug(f"[PIPE] 前文摘要拼接失败: {type(_be).__name__}: {_be}")
            _sum_raw = await _step(
                "总结",
                mood_judge.summarize(_txt_s or text, session_key, _ctx4,
                                     speaker=speaker_name),
                min(6.0, left())) or ""
            summary, _sum_hint = split_summary(_sum_raw)
            if summary:
                _brief_summary = summary
                if not PROMPT_V3:
                    blocks.append(_hdr("总结") + "\n· " + summary)
                stages["总结"] = "✓"
            else:
                stages["总结"] = "—"
        except Exception as e:
            fail("总结", e)
            summary = ""

    # ---------- ④' 理解层：谐音 / 错字（2026-12-02） ----------
    # 用户：「拼装里也要跟她说这里的什么什么是谐音，让她明白原文和理解，有助于回复」。
    # 产出只做两件事：① 扩检索词 ② 一个「只给她自己看」的私有块。
    # ⚠️ 绝不写进「历史对话」/群聊现场，也绝不复述/纠正（见 docs/understanding-layer-design.md）。
    _gloss = {}
    try:
        from . import gloss as _gloss_mod
        _gloss = _gloss_mod.gloss_of(_txt_s or "", extra=_sum_hint)
    except Exception:
        _gloss = {}
    if _gloss.get("pairs"):
        _ptxt = "、".join(f"「{a}」＝「{b}」" for a, b in _gloss["pairs"])
        blocks.append(
            _hdr("这句的意思")
            + f"\n· 这条里的 {_ptxt}（谐音/错别字，按后者理解）"
            + "\n· 顺着这个意思接话就行，不用点破：别复述这一行、别纠正他、也别解释这个词"
        )
        stages["理解"] = f"✓({_gloss.get('source')})"
        try:
            diag.emit("gloss", raw=_gloss.get("raw", "")[:80],
                      gloss=_gloss.get("gloss", ""), conf=_gloss.get("conf"),
                      src=_gloss.get("source"))
        except Exception:
            pass

    # 总结失败就用原话当检索词；媒体消息不要拿整段视觉报告去检索，
    # 否则记忆/图书馆块里又会出现画面细节。
    # 2026-11-27：意图层给了 memory 检索词就优先用它（它只留关键词，
    # 不会被「这句在接哪句」的整句总结稀释）。
    # 2026-12-03：给 RAG 的检索词只留短关键词，绝不把整份 prompt 塞过去。
    if _is_media:
        query = _rq.compact(f"{speaker_name or '对方'} 图片", summary)
    else:
        query = _qs.get("memory") or _rq.compact(text, summary)
    # 谐音/错字：把规范写法追加到检索词后面（原词不动）
    if _gloss.get("terms"):
        query = f"{query} {' '.join(_gloss['terms'])}"
    diag.emit("query", gid=gid,
              src=("media" if _is_media else
                   "atmo" if _qs.get("memory") else
                   "summary" if summary else "raw"),
              q=query)

    # ---------- ⑤⑥ 记忆 + 图书馆（并行，互不等待） ----------
    async def _mem_stage():
        try:
            if PROMPT_V3:
                stages["记忆"] = "—(v3：按需查)"
                return ""
            from . import memory_v2, long_doc as _ld
            _terms, _briefs = [], ""
            # 2026-11-27（外部审计）：流水线是线上真正的取数入口，以前它不知道
            # long_doc → staged 路径上「证据 6000 / 3 篇 × 1900」永远不生效。
            _long = bool(_ld.is_long_doc(text))
            _hits = await _step(
                "记忆",
                asyncio.to_thread(memory_v2.recall, query,
                                  limit=(_ld.EVIDENCE if _long else 4),
                                  speaker_qq=speaker_qq, gid=gid),
                min(3.0, left()), default=[]) or []
            # 2026-12-02 真机：谐音梗题问了 5 次都答错 —— 长 query 会稀释 BM25，
            # 正确答案（「强扭的瓜不甜/补天」只含「补天」一个词）被挤出前 4，
            # 召回到的全是她之前答错的「五彩石」记录。
            # 补救：用 query 的高频 bigram 再召回一路，合并后「纠正句」优先。
            if not _long and len(str(query)) >= 8:
                try:
                    _terms = _top_terms(query, 3)
                    if _terms:
                        async def _extra_recall():
                            out = []
                            for _t in _terms:
                                try:
                                    out.extend(await asyncio.to_thread(
                                        memory_v2.recall, _t, limit=5,
                                        speaker_qq=speaker_qq, gid=gid,
                                        mark_hit=False) or [])
                                except Exception:
                                    pass
                            return out
                        _extra = await asyncio.wait_for(
                            _extra_recall(), timeout=min(1.8, left())) or []
                        if _extra:
                            _hits = _rank_hits(
                                _merge_hits(_hits, _extra), _terms)[:5]
                            logger.info(
                                f"[PIPE] 记忆补充召回 {' '.join(_terms)} → "
                                f"{len(_hits)} 条（纠正句优先）")
                except Exception as e:
                    logger.debug(f"[PIPE] 记忆补充召回跳过: {type(e).__name__}: {e}")
            # 题面太短（主路 0~1 条）时，用上一段的压缩 brief 补一路背景召回。
            # 只补词、不改主路覆盖率；命中标记 bg，prompt 里只能当背景，不许主动提。
            # 只按「真正命中」计数：recall 没命中时会用最近记忆兜底，
            # 那不算题面查到了东西（2026-11-30 集成探针发现）。
            _real = [h for h in _hits if h.get("matched", True)]
            if not _long and len(_real) < BG_TRIGGER and session_key:
                try:
                    from . import segments as _seg
                    _briefs = " ".join(
                        str(r.get("brief") or "").strip()
                        for r in _seg.recent_processed(session_key, 1)
                        if str(r.get("brief") or "").strip()).strip()
                    if _briefs:
                        _bg = await asyncio.wait_for(
                            asyncio.to_thread(
                                memory_v2.recall, _briefs,
                                limit=BG_HITS + 2, speaker_qq=speaker_qq,
                                gid=gid, mark_hit=False),
                            timeout=min(1.5, left()))
                        # 门槛已用 _real 判过；这里只负责补位，别再按总数拦一次
                        _hits = merge_background(_hits, _bg, trigger=0)
                except Exception as e:
                    logger.debug(f"[PIPE] 背景召回跳过: {type(e).__name__}: {e}")
            trace["memory"] = {
                "q": str(query)[:120],
                "terms": list(_terms or []),
                "briefs": str(_briefs or "")[:80],
                "n": len(_hits or []),
                "hits": [_hit_brief(h) for h in (_hits or [])[:6]],
            }
            trace["candidates"]["memory"] = [
                {
                    "id": str(h.get("id") or "")[:8],
                    "score": round(float(h.get("score") or 0.0), 3),
                    "summary": str(h.get("summary") or "")[:40],
                    "bg": bool(h.get("bg")),
                    "fallback": bool(h.get("fallback")),
                }
                for h in (_hits or [])[:6]
            ]
            if not _hits:
                stages["记忆"] = "0"
                return ""
            _has_bg = any(h.get("bg") for h in _hits)
            if _long:
                _parts = []
                for i, h in enumerate(_hits[: max(1, int(_ld.PIECES or 3))], 1):
                    _body = str(h.get("text_full") or h.get("text")
                                or h.get("summary") or "").strip()
                    _body = _body[: max(1, int(_ld.PIECE_CHARS or 1900))]
                    _parts.append(f"【证据 {i}】{str(h.get('ago') or '')}\n{_body}")
                _blob = _hdr("长答证据（正文，可直接引用，别编）") + "\n" + "\n\n".join(_parts)
                _blob = ctx_budget.observe("long_doc_evidence", _blob,
                                           source="pipeline")
                stages["记忆"] = f"{len(_parts)}(长答)"
                return _blob
            _lines = []
            for i, h in enumerate(_hits, 1):
                # [记忆] 标签：让模型一眼分清「这是检索到的旧事」不是当前现场
                _s = (f"{i}. [记忆] {str(h.get('ago') or '')}"
                      f"｜{str(h.get('summary') or '')[:40]}")
                if h.get("bg"):
                    _s += "（旧背景：对方没提就别主动说）"
                _lines.append(_s)
            stages["记忆"] = str(len(_hits))
            _note = ("· 标「旧背景」的只是参考，**不要主动提起这些旧事**；"
                     "对方提起再接。\n" if _has_bg else "")
            return _hdr("记忆") + "\n" + _note + "\n".join(_lines)
        except Exception as e:
            fail("记忆", e)
            return ""

    async def _lib_stage():
        try:
            _gate = ("intent" if _qs.get("library") else
                     "question" if (_want_library(_txt_s or text)
                                    or _want_library(summary)) else "skip")
            trace["candidates"]["library"] = {
                "gate": _gate,
                "gate_score": 1.0 if _gate == "intent" else
                              0.5 if _gate == "question" else 0.0,
                "n": 0,
            }
            if PROMPT_V3:
                stages["图书馆"] = "—(v3：按需查)"
                return ""
            if _lib_task is None:
                _why = ("不是问事" if _gate == "skip"
                        else "图书馆开关关闭")
                stages["图书馆"] = f"—({_why}，不查)"
                trace["library"] = {
                    "seed": str(_lib_seed)[:120], "n": 0, "skip": _why}
                return ""
            # 任务已经在 ④ 之前发出去了，这里只等结果：最多 14s（RAG 实测 5~14s）。
            # 不跟 left() 抢预算：它和总结/记忆是并行的，不是串行叠加。
            _lib = await _step("图书馆", _lib_task, 15.0, default=None)
            _facts = (_lib or {}).get("facts") or []
            trace["library"] = {
                "seed": str(_lib_seed)[:120],
                "n": len(_facts),
                "top": [str(x)[:90] for x in _facts[:4]],
            }
            trace["candidates"]["library"]["n"] = len(_facts)
            diag.emit("library", q=str(_lib_seed)[:80], n=len(_facts),
                      top=[str(x)[:60] for x in _facts[:3]])
            if not _facts:
                stages["图书馆"] = "0"
                return ""
            from . import long_doc as _ld
            _long = bool(_ld.is_long_doc(text))
            _n = 12 if _long else 3
            _c = 1900 if _long else 100
            stages["图书馆"] = str(min(len(_facts), _n))
            _blob = (_hdr("图书馆") + "\n"
                     "（**语料库里的「我/你/他」不是现在的你我他**，只当参考线索，"
                     "别照抄、别当成现在发生的事）\n"
                     + "\n".join(f"· {str(x)[:_c]}" for x in _facts[:_n]))
            if _long:
                _blob = ctx_budget.observe("long_doc_library", _blob,
                                           source="pipeline")
            return _blob
        except Exception as e:
            fail("图书馆", e)
            return ""

    async def _arc_stage():
        # 个人档案库：本地 sqlite，只存 30 天以前（不依赖 RAG、不和图书馆共用）。
        # 查询是毫秒级，所以不像图书馆那样做门控；近 30 天的重复由 archive 的时间窗挡掉。
        try:
            if PROMPT_V3:
                stages["档案库"] = "—(v3：按需查)"
                return ""
            from . import archive
            if not archive.enabled():
                stages["档案库"] = "关"
                return ""
            _hits = await _step(
                "档案库",
                asyncio.to_thread(archive.recall, query,
                                  limit=archive.TOP, gid=gid),
                min(1.5, left()), default=[]) or []
            trace["archive"] = {
                "q": str(query)[:120],
                "n": len(_hits),
                "top": [{"who": str(h.get("who") or "")[:12],
                         "ago": str(h.get("ago") or ""),
                         "cover": h.get("cover"),
                         "title": str(h.get("summary") or "")[:40]}
                        for h in _hits[:4]],
            }
            diag.emit("archive", q=str(query)[:80], n=len(_hits),
                      top=[str(h.get("summary") or "")[:40]
                           for h in _hits[:3]])
            if not _hits:
                stages["档案库"] = "0"
                return ""
            stages["档案库"] = str(len(_hits))
            return archive.render(_hits, n=archive.MIN_AGE_DAYS)
        except Exception as e:
            fail("档案库", e)
            return ""

    # ---------- ⑦ 这条消息回过没有 ----------
    # 先判已回：真回过就不要再跑三路检索（群刷屏时这是纯浪费）。
    replied = False
    try:
        _mid = str(seg_mids[0] if seg_mids else "")
        # ⚠️ 2026-11-24：worker 为了防重投，在进流水线**之前**就把当前 mid
        # 登记进 `_REPLIED_MIDS` 了。这里必须把「本段 mid」排掉，否则每条新消息
        # 都会被判成「已经回过」，模型只会补一句、不敢正常回。
        _rs = ({str(x) for x in (replied_mids or [])}
               - {str(x) for x in (seg_mids or [])})
        replied = bool(_mid and _mid in _rs)
        if replied:
            blocks.append(_hdr("已回") + "\n· 这条消息你已经回过了，**别再回一遍**；"
                          "如果确实还要补充，就只补一句新的。")
            stages["已回"] = "是"
        else:
            stages["已回"] = "否"
    except Exception as e:
        fail("已回", e)

    if not replied:
        _got = await asyncio.gather(_mem_stage(), _lib_stage(), _arc_stage())
        blocks.extend([b for b in _got if b])

    # ---------- ⑧ 白月光说话风格 ----------
    # 「是谁」已经在 ③ 档案块里；这里只给「怎么借他的说话方式」，避免同一件事说两遍。
    try:
        from . import white_moon
        if PROMPT_V3:
            stages["白月光"] = "—(v3：并进风格)"
        elif not getattr(white_moon, "ENABLED", True):
            stages["白月光"] = "关"
        else:
            _tq = str(moon_target_qq or _target_qq or speaker_qq or "").strip()
            _m = white_moon.person_moon(gid, _tq) if (_tq and gid) else {}
            if not _m:
                stages["白月光"] = "—(分不够)"
            else:
                _wm = white_moon.render_style_only(gid, _tq, speaker_name)
                if _wm:
                    # 自定义风格可能是一整套样本，给足 900 字；普通风格摘要很短
                    _wm = ctx_budget.observe("white_moon", _wm.strip(),
                                             source=session_key)
                    blocks.append(_wm[:900])
                    stages["白月光"] = "✓"
                else:
                    stages["白月光"] = "—(没样本)"
    except Exception as e:
        fail("白月光", e)

    if PROMPT_V3:
        try:
            try:
                trace["candidates"]["intent"] = {
                    "kind": str((_brief_atmo or {}).get("kind") or ""),
                    "need_reply": str((_brief_atmo or {}).get("need_reply") or ""),
                    "asks": str((_brief_atmo or {}).get("asks") or "")[:80],
                }
            except Exception:
                pass
            try:
                from .context.anchor import quote_candidate
                _qc = quote_candidate(text) or {}
                _quote = str(_qc.get("text") or "")
                trace["candidates"]["anchor"] = {
                    "score": float(_qc.get("score") or 0.0),
                    "reason": str(_qc.get("reason") or ""),
                    "text": _quote[:60],
                }
            except Exception:
                _quote = ""
            _now = _v3_now_block(_brief_atmo, _brief_summary,
                                 addressed=bool(addressed), quote=_quote)
            if _now:
                blocks.append(_now)
            # 这条到底是不是对她说的（收件人行）：准备怎么回要用它
            _addr = ""
            if gid:
                try:
                    from . import identity as _idt
                    from . import group_scene as _gs
                    _addr = _gs.addressee_line(str(gid), _idt.canonical()) or ""
                except Exception:
                    _addr = ""
                # 现场里的「最后一条」可能已经比这一轮新了（别人插了话）→
                # 说话人对不上就不用，别把别人的收件人安到这条上。
                if _addr and speaker_name and str(speaker_name) not in _addr:
                    _addr = ""
            _brief = _v3_brief(
                state=_brief_state,
                profile=_brief_profile,
                call=_brief_call,
                intent=_brief_atmo,
                summary=_brief_summary,
                target_name=_target_name,
                text=text,
                addr=_addr,
            )
            if _brief:
                blocks.append(_brief)
                stages["准备怎么回"] = "✓"
            trace["brief_inputs"] = {
                "state": _brief_state[:300],
                "profile": _brief_profile[:300],
                "call": _brief_call[:120],
                "intent": dict(_brief_atmo or {}),
                "summary": _brief_summary[:160],
                "target_qq": _target_qq,
                "target_name": _target_name,
            }
            trace["brief_text"] = _brief
        except Exception as e:
            fail("准备怎么回", e)

    _body = "\n\n".join(b for b in blocks if b).strip()
    text_out = (PIPE_HEADER + ("\n\n" + _body if _body else "")).strip()
    cost = time.monotonic() - t_all
    trace["blocks"] = [{"name": str(b).splitlines()[0][:40],
                        "chars": len(str(b))}
                       for b in blocks if b]
    STATS["last"] = {"stages": dict(stages), "cost": round(cost, 2),
                     "chars": len(text_out), "text": text_out,
                     "session": str(session_key or ""),
                     "speaker_qq": str(speaker_qq or ""),
                     "speaker_name": str(speaker_name or ""),
                     "src_text": str(text or "")[:120],
                     "intent": dict(_intent or {}),
                     "trace": trace,
                     "stage_ms": dict(_TURN_MS)}
    _write_turn_metrics(session_key, stages, cost)
    logger.info(
        f"[PIPE] {session_key} {cost:.1f}s｜拉了 {','.join(k for k in STAGE_ORDER if k in stages) or '无'}"
        f"｜{len(text_out)} 字｜{stages}")
    # intent：L0 自检要用 kind（vent 禁方案词）——2026-11-27 从「只渲染进 prompt」
    # 改成也返回结构化结果，chat 就不用再调一次 atmosphere。
    return {"text": text_out, "stages": stages, "summary": summary,
            "replied": replied, "cost": cost, "intent": dict(_intent or {}),
            "trace": trace}


def dump_text() -> str:
    """把「状态 + 完整块」打在一起；单独一个标签，不和模板刷屏混在一起。"""
    last = STATS.get("last") or {}
    if not last:
        return "· 流水线：还没跑过（先让她回一句）"
    lines = [PIPE_HEADER]
    _st = last.get("stages") or {}
    _who = str(last.get("speaker_name") or "").strip()
    _qq = str(last.get("speaker_qq") or "").strip()
    _sess = str(last.get("session") or "").strip()
    if _who or _qq:
        lines.append(f"· 这次是回：{_who or '?'}（{_qq or '?'}）"
                     + (f"｜会话 {_sess}" if _sess else ""))
    _src = str(last.get("src_text") or "").strip().replace("\n", " ")
    if _src:
        lines.append(f"· 要回的原话：{_src[:80]}")
    lines.append(f"· 上次耗时 {last.get('cost')}s｜{last.get('chars')} 字")
    _it = last.get("intent") or {}
    if _it:
        _nr = str(_it.get("need_reply") or "—")
        _q = _it.get("queries") or {}
        lines.append(
            f"· 意图：need_reply={_nr}｜replied={_it.get('replied') or '—'}"
            f"｜在问：{_it.get('asks') or '—'}"
            + (f"｜检索词 {'/'.join(f'{k}={v}' for k, v in _q.items())}" if _q else ""))
    lines.append("· 各步：" + "｜".join(
        f"{k}={_st.get(k, '（没跑）')}" for k in STAGE_ORDER))
    body = str(last.get("text") or "").strip()
    if body.startswith(PIPE_HEADER):
        body = body[len(PIPE_HEADER):].strip()
    if body:
        lines.append("")
        lines.append(body)
    lines.append("")
    lines.append("（这是「上一条要回的消息」的取数，不是 /档案；"
                 "查某个人请用 /档案 @人 文字 或 /测函数 档案 QQ号）")
    return "\n".join(lines)


def stats_text() -> str:
    """`/测函数 流水线`：每一步的耗时 + 上次到底拿到了什么。"""
    if not STATS["runs"]:
        return "· 流水线：还没跑过"
    parts = [f"· 流水线：跑了 {STATS['runs']} 次"
             f"（p95 按最近 ≤{_STAGE_SAMPLES} 次/步）"]
    rows = []
    for k, v in STATS["stage_ms"].items():
        xs = list(STAGE_SAMPLES.get(k) or [])
        rows.append((k, v, _pct(xs, 0.50), p95_of(k)))
    rows.sort(key=lambda x: -x[3])
    for i, (k, v, p50, p95) in enumerate(rows):
        flag = "  ← 最慢" if i == 0 and len(rows) > 1 else ""
        parts.append(f"    {k}: 均值 {v['ms']:.0f}ms｜p50 {p50:.0f}ms"
                     f"｜p95 {p95:.0f}ms（{v['n']} 次）{flag}")
    try:
        rep = perf_stats.p95_report(7)
        if rep.get("turns"):
            parts.append(f"· 近 7 天：{rep['turns']} 轮｜整轮 p95 "
                         f"{rep['turn_p95_ms']:.0f}ms｜最慢 {rep['slowest_stage']}")
    except Exception:
        pass
    last = STATS.get("last") or {}
    if last:
        _st = last.get("stages") or {}
        parts.append(f"· 上次：{last.get('cost')}s｜{last.get('chars')} 字")
        for k in STAGE_ORDER:
            parts.append(f"    {k}: {_st.get(k, '（没跑）')}")
    return "\n".join(parts)
