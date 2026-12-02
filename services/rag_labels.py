# services/rag_labels.py
"""记忆区 / 档案区的检索标签、近义词扩展与结果清洗（2026-11-30）。

用户原话：
  「我们在 BM25 的时候检索也要加上类似标签和近义词扩展。刚好我们好感和
    记忆语料里也有这类标签协助清洗筛选……最终还能增加个时间维度和情感
    阈值维度清洗。」

三件事，都只做「检索侧」，不改写入协议：
  · expand_terms —— 心情近义词簇。查询「高兴」时把「开心/快乐/兴奋」也拿去
    匹配 FTS/标签，但覆盖率（bm）仍按原词算，等价词不把无关记忆顶成强相关。
  · emotion_intent —— 显式情绪短语（「开心的事」「难过的事」）→ valence 阈值。
    只在短语明确出现时生效，不做泛化情绪判断。
  · clean_hits —— 查完再清洗：时间窗 / valence 阈值 / mood_dir / 好感阈值。
    它们是**过滤**，不是加分（旧版「上周的事」会混进去年就栽在这里）。

好感阈值需要读 profiles，这里用传入的 affinity_of 回调，避免下层 import 上层。
"""
from __future__ import annotations

# 近义词簇：只用 2 字词，保证和 memdb.tokenize / tool_index.words 的
# unigram+bigram 切词能对上（「美滋滋」这种三字词在 FTS 里永远命中不了）。
_EMO_CLUSTERS = (
    ("开心", "高兴", "快乐", "兴奋", "愉快", "欢喜"),
    ("难过", "伤心", "委屈", "难受", "低落", "郁闷", "沮丧"),
    ("生气", "愤怒", "火大", "烦躁", "暴躁", "上头"),
    ("害怕", "紧张", "焦虑", "慌张", "不安"),
    ("感动", "暖心", "破防"),
    ("疲惫", "很累", "好累", "困了"),
)

# 实体/关系簇（2026-12-01）：称呼类。只扩召回面，**不判同义**（P6）——
# 查「表姐」把「表哥/认亲」也捞出来，是为了让她想起来，不是认定两者相等。
# 同一簇里的每条记忆都原样保留并列，系统不做一致性裁决。
_ENTITY_CLUSTERS = (
    ("表哥", "表姐", "表妹", "表弟", "认亲", "认哥", "认姐", "表兄"),
    ("主人", "老大", "老板", "群主", "房东"),
    ("妈妈", "妈咪", "老妈", "母亲"),
    ("爸爸", "爹地", "老爸", "父亲"),
    ("老婆", "媳妇", "对象", "男友", "女友"),
)

# 显式情绪短语：只有这么问才当过滤条件，普通聊天里的「开心」不当阈值。
_POS_PHRASES = ("开心的事", "高兴的事", "快乐的事", "好事", "爽的事", "开心的时候")
_NEG_PHRASES = ("难过的事", "伤心的事", "委屈的事", "不开心的事", "难受的事",
                "生气的事", "郁闷的事", "emo 的事", "emo的事")


def expand_terms(terms) -> set:
    """词集合 → 同簇近义词（不含原词）。只扩 2 字词。

    2026-12-01：情绪簇 + 实体/关系簇一起扩。只扩**召回面**，不加权、不合并。
    """
    ts = {str(t) for t in (terms or []) if str(t)}
    out = set()
    for cluster in (_EMO_CLUSTERS + _ENTITY_CLUSTERS):
        words = {w for w in cluster if len(w) == 2}
        if ts & words:
            out |= words
    return out - ts


def emotion_intent(text: str) -> dict:
    """「开心的事 / 难过的事」→ {"valence_min": .2} / {"valence_max": -.2}。"""
    t = str(text or "")
    if any(p in t for p in _NEG_PHRASES):
        return {"valence_max": -0.2}
    if any(p in t for p in _POS_PHRASES):
        return {"valence_min": 0.2}
    return {}


def clean_hits(hits, *, ts_range=None, valence_min=None, valence_max=None,
               mood_dir: str = "", affinity_min=None, affinity_max=None,
               affinity_of=None) -> list:
    """检索结果清洗（保序）。字段缺失按 0 处理，不因脏数据整批丢掉。

    ts_range：左闭右开 (start, end)，按 created_at；
    valence_min/max：情绪好坏阈值（-1~1）；
    mood_dir：pos/neg/neutral，按 delta 符号；
    affinity_min/max：按 hit.about_qq 查好感（affinity_of 回调）。
    """
    out = []
    _rng = None
    if ts_range:
        try:
            _rng = (float(ts_range[0]), float(ts_range[1]))
        except Exception:
            _rng = None
    _vmin = None if valence_min is None else float(valence_min)
    _vmax = None if valence_max is None else float(valence_max)
    _need_aff = (affinity_min is not None or affinity_max is not None)
    _amin = None if affinity_min is None else float(affinity_min)
    _amax = None if affinity_max is None else float(affinity_max)
    for h in (hits or []):
        if not isinstance(h, dict):
            continue
        try:
            ts = float(h.get("created_at") or h.get("ts") or 0)
        except Exception:
            ts = 0.0
        if _rng and (ts < _rng[0] or ts >= _rng[1]):
            continue
        if _vmin is not None or _vmax is not None:
            try:
                v = float(h.get("valence") or 0.0)
            except Exception:
                v = 0.0
            if _vmin is not None and v < _vmin:
                continue
            if _vmax is not None and v > _vmax:
                continue
        if mood_dir in ("pos", "neg", "neutral"):
            try:
                d = float(h.get("delta"))
            except (TypeError, ValueError):
                d = 0.0
            if mood_dir == "pos" and d <= 1e-3:
                continue
            if mood_dir == "neg" and d >= -1e-3:
                continue
            if mood_dir == "neutral" and abs(d) > 1e-3:
                continue
        if _need_aff and affinity_of is not None:
            qq = str(h.get("about_qq") or "").strip()
            try:
                a = float(affinity_of(qq)) if qq.isdigit() else 0.0
            except Exception:
                a = 0.0
            if _amin is not None and a < _amin:
                continue
            if _amax is not None and a > _amax:
                continue
        out.append(h)
    return out
