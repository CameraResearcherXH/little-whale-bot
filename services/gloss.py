# services/gloss.py
"""理解层：谐音 / 错字的内部注解（gloss）。

设计：docs/understanding-layer-design.md（2026-12-02）

为什么要有这一层
----------------
用户打的字 ≠ 用户想说的意思。群聊里「蚌埠住了」=「绷不住了」、「小京鱼」=「小鲸鱼」。
她的**理解**其实没问题（模型本来就懂常见谐音），真正会断的是两处**字面匹配**：
  · 记忆召回 / 图书馆检索（bigram 重叠，字不对就匹配不上）
  · 认人（`group_roster.find` 是精确>前缀>子串）
所以这一层只产出「注解」，喂给检索、私有提示块、认人，**不改变原文**。

红线（写在代码里，防止后来的人加需求时踩）
------------------------------------------
1. 只注解，不改写：返回的 `gloss` 是**并列**的一份，调用方自己决定怎么用；
2. 绝不进「历史对话」块（那段是「谁说了什么」，写进去她会把注解当成别人说的话）；
3. 回复里绝不复述、绝不纠正 —— 提示块必须写「别复述、别纠正」（见 reply_pipeline）；
4. 高置信才注解：只认词表里的（精确匹配 conf=0.95 / 拼音同音 conf=0.8）；
5. 词表只收「明显是替代写法」的。故意打错当语气词的（「草」）不要收，
   否则她会去纠正用户 —— 那是最破坏气氛的行为。

两层来源
--------
① 词表精确匹配（**无依赖**）：`_HOMOPHONE_CLUSTERS` 里的变体 → 规范词
② 拼音同音（需 `pypinyin`，没装就整层跳过）：2~4 字窗口拼音相同、汉字不同 → 词表规范词

`pypinyin` 是纯 Python，但要改 requirements.txt + 重建镜像才持久；
没装时 ① 仍然工作，`same_sound()` 返回 False（认人退回原三级）。
"""
from __future__ import annotations

import os
import re

ENABLED = os.getenv("GLOSS", "on").strip().lower() not in (
    "off", "0", "false", "no", "关")
MAX_PAIRS = 3

# ================== 词表 ==================
# 格式：(规范词, 变体1, 变体2, ...)
# 只收**群里真出现过**、且明显是替代写法的。宁缺毋滥：
# 误注解一次，她就会去「纠正」用户，比不帮还糟。
# ⚠️ 2026-12-02 用「本群 dialogue 实际出现次数」筛过一轮（scripts/eval_gloss.py --mine）：
#    只保留真出现过的；没出现过的先删（留着只会增加误注解面）。
#    想加回来：先跑 `python scripts/eval_gloss.py --mine` 看次数，再决定。
_HOMOPHONE_CLUSTERS = (
    # 示例级：只在群里出现过 1 次，但它是「谐音梗」的标准样例，留着做回归
    ("绷不住了", "蚌埠住了", "崩不住了", "绷不注了", "崩不注了"),
    ("看看", "康康"),            # 本群 10 次，最常用的一条
    ("小狗", "修勾"),            # 3 次
    ("真的假的", "尊嘟假嘟"),     # 3 次
    ("姐妹", "集美"),            # 2 次
    ("这样子", "酱紫"),          # 2 次
    ("什么", "神马"),            # 2 次
)

# ❌ 明确**不收**的（写在这里防止以后有人「好心」加回来）：
#   · 芜湖 → 呜呼：本群 91 次全是 @ 一个昵称叫「芜湖」的群友（QQ 1162706792）。
#     加进去会把她对群友的称呼注解成感叹词，比不帮更糟。
#   · 破防 / 摆烂 / 躺平 / 拿捏 / 格局 / 离谱：是网络词，不是谐音，模型本来就懂。
#   · 草 / 蚌 / 绝：单字或语气词，故意打错，注解了就变成「纠正用户」。

_CJK = re.compile(r"[\u4e00-\u9fa5]")

# 变体 → 规范词（精确匹配用）。长变体优先，避免「蚌埠」抢先命中「蚌埠住了」。
_EXACT: dict = {}
for _cluster in _HOMOPHONE_CLUSTERS:
    _canon, _variants = _cluster[0], _cluster[1:]
    for _v in _variants:
        if _v and _v != _canon:
            _EXACT[_v] = _canon
_EXACT_ORDER = sorted(_EXACT, key=len, reverse=True)

_PY_INDEX: dict | None = None      # {(syllable,...): 规范词}
_PY_BROKEN = False                 # 尝试过且失败 → 不再重试


def _lazy_pinyin():
    """拿 pypinyin.lazy_pinyin；没装返回 None（整层跳过，绝不影响启动）。"""
    global _PY_BROKEN
    if _PY_BROKEN:
        return None
    try:
        from pypinyin import lazy_pinyin  # type: ignore
        return lazy_pinyin
    except Exception:
        _PY_BROKEN = True
        return None


def _syllables(text: str) -> tuple:
    """汉字串 → 无声调拼音元组（非汉字原样小写）。"""
    fn = _lazy_pinyin()
    if not fn:
        return ()
    try:
        return tuple(str(x).lower() for x in fn(str(text or "")))
    except Exception:
        return ()


def _py_index() -> dict:
    """{拼音元组: 规范词}，只建一次。"""
    global _PY_INDEX
    if _PY_INDEX is not None:
        return _PY_INDEX
    idx = {}
    if _lazy_pinyin():
        for _cluster in _HOMOPHONE_CLUSTERS:
            canon = _cluster[0]
            if not _CJK.search(canon):
                continue          # 纯英文（thank you）走精确匹配就够
            syl = _syllables(canon)
            if len(syl) >= 2:
                idx.setdefault(syl, canon)
    _PY_INDEX = idx
    return idx


def _pick_spans(t: str, pairs: list) -> list:
    """按长度降序取不重叠的命中（「蚌埠住了」命中后不再单独算「蚌埠」）。"""
    taken = []          # [(start, end)]
    out = []
    for var, canon in sorted(pairs, key=lambda p: -len(p[0])):
        start = 0
        while True:
            i = t.find(var, start)
            if i < 0:
                break
            j = i + len(var)
            if all(j <= a or i >= b for a, b in taken):
                taken.append((i, j))
                out.append((var, canon))
                break
            start = i + 1
    return out


def gloss_of(text: str, *, extra: str = "") -> dict:
    """把一句话里的谐音/错字注解出来。

    `extra`：LLM 摘要顺带给的「检索词」（流水线第④步），优先级低于词表，
    只在词表没命中时补一条（来源标 llm）。

    返回：
      {"raw": 原话, "gloss": "蚌埠住了＝绷不住了；…",
       "pairs": [[变体, 规范词], ...], "terms": [规范词, ...],
       "conf": 0.95/0.8/0.0, "source": "rule"|"pinyin"|"llm"|"none"}
    """
    t = str(text or "")
    out = {"raw": t, "gloss": "", "pairs": [], "terms": [],
           "conf": 0.0, "source": "none"}
    if not ENABLED or not t.strip():
        return out

    pairs = []
    # ① 词表精确匹配（无依赖，conf 最高）
    for var in _EXACT_ORDER:
        if var in t:
            pairs.append((var, _EXACT[var]))
    pairs = _pick_spans(t, pairs)
    conf, source = (0.95, "rule") if pairs else (0.0, "none")

    # ② 拼音同音（只在词表没命中时用，且只认词表里的规范词）
    if not pairs and _lazy_pinyin():
        idx = _py_index()
        if idx:
            cand = []
            n_max = min(4, len(t))
            for n in range(n_max, 1, -1):
                for i in range(0, len(t) - n + 1):
                    w = t[i:i + n]
                    if not all(_CJK.match(c) for c in w):
                        continue
                    canon = idx.get(_syllables(w))
                    if canon and canon != w:
                        cand.append((w, canon))
            pairs = _pick_spans(t, cand)[:MAX_PAIRS]
            if pairs:
                conf, source = 0.8, "pinyin"

    # ③ LLM 顺带给的检索词：词表没命中才补，且必须真的不同
    hint = str(extra or "").strip()
    if not pairs and hint and hint not in t and len(hint) <= 12:
        pairs = [(t.strip()[:12], hint)]
        conf, source = 0.6, "llm"

    pairs = pairs[:MAX_PAIRS]
    out["pairs"] = [[a, b] for a, b in pairs]
    out["terms"] = [b for _, b in pairs]
    out["gloss"] = "；".join(f"{a}＝{b}" for a, b in pairs)
    out["conf"] = conf
    out["source"] = source
    return out


def same_sound(a: str, b: str) -> bool:
    """两个称呼是不是「同音不同字」（小鲸鱼 vs 小京鱼）。

    认人用（`group_roster.find` 第四档）。约束：
      · 长度相同、2~8 字、全是汉字；
      · 字不同（完全一样就不算「同音兜底」，那是精确匹配的活）；
      · 拼音逐字相同。
    拼音不可用（没装 pypinyin）时返回 False —— 认人退回原来的三级，不会误认。
    """
    x, y = str(a or "").strip(), str(b or "").strip()
    if not x or not y or x == y:
        return False
    if len(x) != len(y) or not (2 <= len(x) <= 8):
        return False
    if not (all(_CJK.match(c) for c in x) and all(_CJK.match(c) for c in y)):
        return False
    sx, sy = _syllables(x), _syllables(y)
    return bool(sx) and sx == sy


def status_text() -> str:
    """给 /测函数 用：这一层到底有没有在工作。"""
    py = "pypinyin 已装" if _lazy_pinyin() else "pypinyin 未装（只剩词表精确匹配）"
    return (f"· 理解层 gloss：{'开' if ENABLED else '关'}｜词表 {len(_EXACT)} 条"
            f"｜{py}｜拼音索引 {len(_py_index())} 条")
