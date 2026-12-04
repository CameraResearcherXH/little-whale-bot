# services/style_packs.py
"""她自己的「回复语料库」（2026-12-03，用户定稿）。

为什么要单独一层：
  · `style_vault` 学的是**别人怎么说话**（群友/对方），用来靠拢；
  · `expression` 学的是**这个群的口癖**，一次只抽 1+1 条；
  · 这一层存的是**她自己以前怎么回**，按「性格 / 梗串子」两池取，
    给最终 API 2 条候选，让它选一个改成自己的话。

两池（用户原话）：
  · 性格类：可爱 / 傲娇 / 温柔 / 毒舌 / 普通（按当前人格白名单）；
  · 梗串子类：梗 / 串子 / 抽象 / 复读（只在接梗/吐槽场景开，最多 1 条）。

数据从哪来：
  · `data/dialogue/<day>.jsonl` 里 `kind="bot"` 的历史回复（默认最近 14 天）；
  · 只收 4~60 字、有标点/语气、无系统残留的句子；
  · 去重后按质量排序，落 `data/style_packs/bot.jsonl`。

为什么不直接让 API 拼句子：
  拼好的句子会变成模板机；这里只给「候选」，prompt 明确写
  「选一个最贴的，改成你自己的话；别照抄、别解释」。
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from pathlib import Path

from core import tuning

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

from . import diag
from . import style_vec as _vec

ENABLED = bool(tuning.i("STYLE_PACKS_ENABLED"))
MAX = max(40, tuning.i("STYLE_PACKS_MAX"))
MIN_Q = tuning.f("STYLE_PACKS_QUALITY_MIN")
SAMPLE_CHARS = max(20, tuning.i("STYLE_PACKS_SAMPLE_CHARS"))
MINE_DAYS = max(1.0, tuning.f("STYLE_PACKS_MINE_DAYS"))
VEC_W = tuning.f("STYLE_PACKS_VEC_W")

FILE = Path(os.getenv("STYLE_PACKS_FILE", "data/style_packs/bot.jsonl"))
# 人工种子：补温柔/毒舌/阴阳/凡尔赛这些「挖不出来」的池子
SEED_FILE = Path(os.getenv("STYLE_PACKS_SEED", "data/style_packs/seed.jsonl"))
DIALOGUE_DIR = Path(os.getenv("STYLE_PACKS_DIALOGUE_DIR", "data/dialogue"))

# 当前人格允许哪些「性格池」。梗池不受这个限制，但只给 1 条。
_PERSONA_STYLES = {
    "小鲸鱼proplus": ("可爱", "傲娇", "温柔", "毒舌", "普通"),
    "病娇鱼": ("病娇", "温柔", "毒舌", "普通"),
    "杠精鱼": ("毒舌", "杠精", "普通"),
    "闷骚鱼": ("闷骚", "温柔", "普通"),
    "口蜜腹剑鱼": ("温柔", "毒舌", "阴阳", "普通"),
    "圣母婊鱼": ("温柔", "阴阳", "普通"),
    "伪君子鱼": ("温柔", "阴阳", "普通"),
    "色情鱼": ("可爱", "傲娇", "普通"),
}
_DEFAULT_STYLES = ("可爱", "傲娇", "温柔", "毒舌", "普通")

_MEME_RE = re.compile(r"(666|笑死|急了|典中典|绷不住|抽象|复读|串子|孝子)")
_TSUN_RE = re.compile(r"(才不|哼|谁要|别想|笨蛋|讨厌|懒得|急什么)")
_CUTE_RE = re.compile(r"(呀|啦|嘛|嘿嘿|呜|～|~|欸|诶)")
_SOFT_RE = re.compile(r"(没事吧|别难过|别哭|抱抱|辛苦|我在呢|我陪你)")
_SHARP_RE = re.compile(r"(菜鸡|笑死|离谱|闭嘴|滚)")
_FLEX_RE = re.compile(r"(也就|随便|不小心|一般般|没什么|不难)")
_MESU_RE = re.compile(r"(杂鱼|雌小鬼)")
_NOISE_RE = re.compile(r"(系统|工具|抱歉|作为AI|▍|\[\[|\]\]|https?://)")
_PUNCT_RE = re.compile(r"[，。！？…~、；：]")
# LLM 偶尔不按白名单输出；统一映射到可用 style，别让它们变成死数据
_STYLE_ALIAS = {"阴阳": "梗", "自然": "普通", "串子": "梗", "抽象": "梗"}
_LAST_MINE = {"at": 0.0}


def enabled() -> bool:
    return bool(ENABLED)


def _clean(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"\[[^\]]{1,24}\]", "", s)      # [表情:...] / [图片]
    s = re.sub(r"<[^>]{1,32}>", "", s)          # <reply:...>
    s = re.sub(r"https?://\S+", "", s)
    s = s.replace("[[", "").replace("]]", "")
    s = " ".join(s.split()).strip(" ，,、~")
    return s[:SAMPLE_CHARS]


def _tag(text: str) -> dict:
    """给一条回复打 scene / tone / style / quality。规则先行，够用再迭代。"""
    s = str(text or "")
    n = len(s)
    if _MEME_RE.search(s):
        style, scene, tone = "梗", "接梗", "阴阳"
    elif _MESU_RE.search(s):
        style, scene, tone = "雌小鬼", "吐槽", "冲"
    elif _TSUN_RE.search(s):
        style, scene, tone = "傲娇", "吐槽", "冲"
    elif _CUTE_RE.search(s):
        style, scene, tone = "可爱", "随口", "软"
    elif _SOFT_RE.search(s):
        style, scene, tone = "温柔", "安慰", "软"
    elif _SHARP_RE.search(s):
        style, scene, tone = "毒舌", "吐槽", "冲"
    elif _FLEX_RE.search(s):
        style, scene, tone = "凡尔赛", "随口", "自然"
    else:
        style, scene, tone = "普通", "随口", "自然"

    if re.search(r"[?？]", s) and scene == "随口":
        scene = "问"
    if n <= 8 and tone == "自然":
        tone = "短"

    q = 0.3
    if 6 <= n <= 40:
        q += 0.2
    if _PUNCT_RE.search(s):
        q += 0.2
    if not _NOISE_RE.search(s):
        q += 0.2
    if len(set(s)) / max(1, n) > 0.5:
        q += 0.1
    return {"t": s, "scene": scene, "tone": tone,
            "style": style, "quality": round(min(1.0, q), 2)}


def _load() -> list:
    rows, seen = [], {}
    for fp in (SEED_FILE, FILE):
        try:
            for line in fp.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if not isinstance(r, dict) or not str(r.get("t") or "").strip():
                    continue
                if "quality" not in r or "style" not in r:
                    r.update(_tag(str(r["t"])))
                _st = str(r.get("style") or "普通")
                r["style"] = _STYLE_ALIAS.get(_st, _st)
                if fp == SEED_FILE:
                    r["seed"] = True
                t = str(r["t"])
                old = seen.get(t)
                # 同一条以质量高的为准；种子质量通常更高，不会被挖出来的覆盖
                if old is None or float(r.get("quality") or 0) > float(old.get("quality") or 0):
                    seen[t] = r
        except Exception:
            continue
    rows = list(seen.values())
    return rows


def _save(rows: list) -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        tmp.replace(FILE)
    except Exception as e:
        logger.debug(f"[STYLE-PACK] 写入失败: {type(e).__name__}: {e}")


def mine(days: float | None = None, *, force: bool = False) -> int:
    """从对话日志挖她自己的回复。返回写入条数。"""
    if not ENABLED:
        return 0
    days = float(days if days is not None else MINE_DAYS)
    cutoff = time.time() - days * 86400
    seen: dict[str, dict] = {}
    try:
        files = sorted(DIALOGUE_DIR.glob("*.jsonl"))
    except Exception:
        return 0
    for fp in files:
        try:
            if fp.stat().st_mtime < cutoff:
                continue
            for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if not isinstance(r, dict) or str(r.get("kind")) != "bot":
                    continue
                at = float(r.get("ts") or 0)
                if at < cutoff:
                    continue
                s = _clean(str(r.get("text") or ""))
                if len(s) < 4 or _NOISE_RE.search(s):
                    continue
                tag = _tag(s)
                if tag["quality"] < 0.45:
                    continue
                old = seen.get(s)
                if not old or at > float(old.get("at") or 0):
                    tag["at"] = round(at, 1)
                    tag["gid"] = str(r.get("gid") or "")[:32]
                    seen[s] = tag
        except Exception:
            continue
    rows = sorted(seen.values(), key=lambda r: (-float(r.get("quality") or 0),
                                                -float(r.get("at") or 0)))[:MAX]
    if rows or force:
        _save(rows)
    diag.emit("style_packs", n=len(seen), kept=len(rows), days=days)
    logger.info(f"[STYLE-PACK] 挖到 {len(seen)} 条，留 {len(rows)} 条（最近 {days:g} 天）")
    return len(rows)


def _allowed(persona: str) -> tuple:
    return _PERSONA_STYLES.get(str(persona or ""), _DEFAULT_STYLES)


def _ranked(scene: str, persona: str, pool: str, gid: str,
            vec_map: dict | None = None, query: str = "") -> list:
    """返回按分数降序的 [(score, row)]，不做随机。"""
    if vec_map is None and query:
        try:
            vec_map = _vec.scores(query)
        except Exception:
            vec_map = None
    rows = _load()
    if not rows:
        return []
    scene = str(scene or "").strip()
    allowed = _allowed(persona)
    now = time.time()
    cand = []
    for r in rows:
        q = float(r.get("quality") or 0)
        if q < MIN_Q:
            continue
        st = str(r.get("style") or "普通")
        text = str(r.get("t") or "")
        sc = str(r.get("scene") or "随口")
        if pool == "meme":
            if st not in ("梗", "串子", "雌小鬼") or len(text) > 28:
                continue
            # 雌小鬼只给允许它的人格，别让小鲸鱼突然变雌小鬼
            if st == "雌小鬼" and st not in allowed:
                continue
        else:
            if st in ("梗", "串子", "雌小鬼") or st not in allowed:
                continue
            # 太长/太像解释的句子会把人机感带回来，不进性格池
            if len(text) > 32 or re.search(r"(因为|所以|其实|不过|但是)", text):
                continue
        scene_match = 1.0 if (scene and sc == scene) else (
            0.5 if sc == "随口" else 0.0)
        # 场景-性格亲和：安慰优先温柔，吐槽优先傲娇/毒舌，问优先普通/可爱
        _aff = {"安慰": ("温柔",), "吐槽": ("傲娇", "毒舌"),
                "问": ("普通", "可爱"), "接梗": ("普通", "可爱")}
        if st in _aff.get(scene, ()):
            scene_match = min(1.0, scene_match + 0.4)
        age_days = max(0.0, now - float(r.get("at") or now)) / 86400.0
        recency = max(0.0, 1.0 - age_days / max(1.0, MINE_DAYS))
        # 场景权重调高：否则「随口」的高质量句会永远压过场景对得上的句
        score = q * 0.5 + recency * 0.2 + scene_match * 0.3
        # 同群优先：别把 A 群的梗原样搬到 B 群
        if gid and str(r.get("gid") or "") == str(gid):
            score += 0.05
        # 人工种子略加权：保证温柔/毒舌/阴阳这些稀缺池至少能进候选
        if r.get("seed"):
            score += 0.06
        # 向量相似度：梗不一定带梗词，语义近的句子也能进候选
        if vec_map:
            score += max(0.0, float(vec_map.get(text) or 0.0)) * VEC_W
        cand.append((score, r))
    cand.sort(key=lambda x: -x[0])
    return cand


def pick(scene: str = "", persona: str = "", pool: str = "persona",
         limit: int = 1, gid: str = "", query: str = "") -> list:
    """按场景/人格从两池里取候选（单池，随机一条）。"""
    cand = _ranked(scene, persona, pool, gid, query=query)
    if not cand:
        return []
    top = cand[:max(4, int(limit) * 4)]
    try:
        pick = random.choices(
            top, weights=[max(0.01, float(s)) for s, _ in top], k=1)[0]
    except Exception:
        pick = top[0]
    out, seen = [pick[1]], {str(pick[1].get("t") or "")}
    for _, r in cand:
        if len(out) >= max(1, int(limit)):
            break
        t = str(r.get("t") or "")
        if t in seen:
            continue
        seen.add(t)
        out.append(r)
    return out


def menu(scene: str = "", persona: str = "", gid: str = "",
         mood: float = 0.0, limit: int = 5, query: str = "") -> list:
    """给 API 的候选菜单：2 条性格 + 0~2 条梗/阴阳，让它按上下文自己选。

    2026-12-03 用户：她心情波动时会争执/吐槽，但系统规则 + 模型道德感
    会让她不敢选阴阳/串子。所以不再替她预选一条，而是把「性格 + 梗」
    摊开，标注风格，让她按「最想回的那句」挑。
    """
    _ensure_mined()
    out, seen = [], set()
    vec_map = {}
    if query:
        try:
            vec_map = _vec.scores(query) or {}
        except Exception:
            vec_map = {}

    def _take(pool: str, n: int) -> None:
        cand = _ranked(scene, persona, pool, gid, vec_map=vec_map)
        by_style = {}
        for score, r in cand:
            st = str(r.get("style") or "普通")
            if st not in by_style:
                by_style[st] = (score, r)
        for score, r in sorted(by_style.values(), key=lambda x: -x[0])[:n]:
            t = str(r.get("t") or "")
            if t and t not in seen:
                seen.add(t)
                out.append(r)

    _take("persona", 2)
    # 2026-12-03 用户：不要硬逻辑替她挑；梗/阴阳也摊开，由 LLM 结合
    # 人设底色/心情/好感/场景自己决定用不用（安慰/正经时 prompt 会提示别选）。
    _take("meme", 2)
    # 向量召回的「语义最近」单独塞一条：梗不一定带梗词，BM25 排不上来
    if vec_map:
        try:
            _vt, _vs = max(vec_map.items(), key=lambda kv: kv[1])
            if _vs >= 0.35 and _vt not in seen:
                _row = next((r for r in _load()
                             if str(r.get("t") or "") == _vt), None)
                if _row and len(out) < max(1, int(limit)):
                    _row = dict(_row)
                    _row["semantic"] = True
                    out.append(_row)
                    seen.add(_vt)
        except Exception:
            pass
    return out[:max(1, int(limit))]


def polish(draft: str, scene: str = "", persona: str = "", gid: str = "",
           mood: float = 0.0, limit: int = 2) -> list:
    """草稿 → 向量检索 → 最贴的 1~2 条语气样本（给二次加工）。

    2026-12-03 用户：她先按上下文回一版，再拿这版去做语义检索，
    找最串/最阴阳/最像她想说的那条，加工后再给她看。
    所以 query 是**草稿**，不是用户原话。
    """
    q = " ".join(str(draft or "").split())[:300]
    if not q:
        return []
    try:
        vec = _vec.scores(q)
    except Exception:
        vec = {}
    if not vec:
        return []
    desired = (("梗", "毒舌", "傲娇")
               if (scene in ("吐槽", "接梗") or float(mood or 0) < -0.15)
               else ("可爱", "傲娇", "温柔"))
    allowed = _allowed(persona)
    cand = []
    for r in _load():
        st = str(r.get("style") or "普通")
        if st not in desired:
            continue
        if st not in allowed and st != "梗":
            continue
        t = str(r.get("t") or "")
        s = float(vec.get(t) or 0.0)
        if s < 0.25:
            continue
        ql = float(r.get("quality") or 0)
        if ql < MIN_Q:
            continue
        cand.append((s * 0.8 + ql * 0.2, r))
    cand.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for _, r in cand:
        t = str(r.get("t") or "")
        if t in seen:
            continue
        seen.add(t)
        out.append(r)
        if len(out) >= max(1, int(limit)):
            break
    return out


def _ensure_mined() -> None:
    """一天最多挖一次：文件不存在/超过 24h 就重挖。"""
    now = time.time()
    if now - float(_LAST_MINE.get("at") or 0) < 3600:
        return
    _LAST_MINE["at"] = now
    try:
        if FILE.exists() and now - FILE.stat().st_mtime < 86400:
            return
    except Exception:
        pass
    try:
        mine()
    except Exception as e:
        logger.debug(f"[STYLE-PACK] 自动挖掘失败: {type(e).__name__}: {e}")


def render(scene: str = "", persona: str = "", gid: str = "") -> str:
    """给 API 的候选卡：1 条性格 + 0~1 条梗。"""
    if not ENABLED:
        return ""
    _ensure_mined()
    scene = str(scene or "").strip()
    p = pick(scene, persona, "persona", 1, gid=gid)
    m = []
    if scene in ("", "接梗", "吐槽"):
        m = pick(scene, persona, "meme", 1, gid=gid)
    if not p and not m:
        return ""
    lines = ["▍语气候选（选一个最贴的，改成你自己的话；别照抄、别解释）"]
    if p:
        lines.append(f"· 性格：{str(p[0].get('t') or '')[:40]}")
    if m:
        lines.append(f"· 梗：{str(m[0].get('t') or '')[:40]}")
    return "\n".join(lines)[:260]


def render_menu(scene: str = "", persona: str = "", gid: str = "",
                mood: float = 0.0, query: str = "") -> str:
    """候选菜单：2 条性格 + 0~2 条梗/阴阳 + 1 条语义最近，让 API 自己选。"""
    if not ENABLED:
        return ""
    items = menu(scene=scene, persona=persona, gid=gid, mood=mood,
                 limit=5, query=query)
    if not items:
        return ""
    lines = ["▍语气候选（按当前心情/场景选最贴的一条，改成你自己的话；"
             "别照抄、别解释）"]
    for i, r in enumerate(items, 1):
        _tag = "语义" if r.get("semantic") else "候选"
        lines.append(f"· [S{i}·{_tag}·{r.get('style')}·{r.get('tone')}] "
                     f"{str(r.get('t') or '')[:24]}")
    lines.append("（用哪条可在末尾加 [[STYLE|S1]]，系统会剥掉、不会发出去；"
                 "都不贴就别加。安慰/正经时别选梗/阴阳；"
                 "现在烦/被冒犯时阴阳/怼可以用，但别骂人、别攻击家人。）")
    return "\n".join(lines)[:420]


def stats() -> dict:
    rows = _load()
    by_style = {}
    for r in rows:
        k = str(r.get("style") or "普通")
        by_style[k] = by_style.get(k, 0) + 1
    return {"n": len(rows), "styles": by_style,
            "file": str(FILE), "min_q": MIN_Q}
