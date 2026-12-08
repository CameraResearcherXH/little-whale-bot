# services/sticker_semantic.py
"""表情标签语义路由：心情词 / 短语 → 库里语义最接近的标签。

用户 2026-12-08：
  「搜表情可以根据判读的心情名词或者短语，或者根据『准备怎么回』里的心情
    来语义搜索 sticker 语义最接近的标签名词发表情。收表情也可以对接判读的
    心情名词或者短语来语义对应词语去命名收藏表情包。」

为什么要有这一层：
  · 以前靠 `sticker_receiver._TAG_HINTS` + `sticker_sender.REPLY_FALLBACK_TAG`
    两张**硬编码关键词表**（「晕→困」「火→生气」），只覆盖几十个词；
  · 她写「心里发酸」「被戳到」「笑得不行」「麻了」→ 全部落空 → 静默不发；
  · 而库里其实有「委屈 / 撒娇 / 嘲笑 / 标签标记为压力我？」这些桶。

三级匹配（由快到慢，命中即返回）：
  ① 短语表   —— 心情短语 → 标签，确定性，零延迟（覆盖 QQ 里真会说的话）
  ② 心情档位 —— 当前心情值 → label_for() 的 10 个名词 → 标签
  ③ 字面相似 —— 2-gram Jaccard（标签名 + 库内 desc 聚合），兜住长尾

④ 向量相似 —— 2026-12-08 接上了 `services/embed`（本地 bge-m3 → DashScope
   text-embedding-v3）。有向量就用它，没有就退回上面三级。
   同步的 `best()` 只走前三（不阻塞）；异步的 `best_async()` 才会用向量。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from nonebot import logger

# ================= ① 短语表：QQ 里真会说的话 → 标签 =================
# 左边是「她会写进 <sticker:…> 的东西」或「判读给的反应词」，
# 右边必须是库里**真实存在**的标签（见 sticker_library.TAG_LIBRARY）。
_PHRASE_TAG: list[tuple[tuple[str, ...], str]] = [
    # 笑 / 嘲
    (("笑死", "笑得不行", "哈哈哈", "哈哈", "好笑", "乐了", "绷不住",
      "笑出声", "笑不活", "太逗"), "嘲笑"),
    (("嘲讽", "就这", "不屑", "阴阳", "阴阳怪气"), "嘲笑"),
    # 无语 / 服气
    (("无语", "服了", "离谱", "翻白眼", "无奈", "摊手", "6", "离谱了",
      "整不会了", "沉默"), "无语"),
    # 生气
    (("生气", "火大", "烦死", "气死", "恼火", "冒火", "炸了", "烦"), "生气"),
    # 委屈 / 难过 / 酸
    (("委屈", "心里发酸", "发酸", "酸了", "吃醋", "被冷落", "可怜",
      "想被哄", "难过", "伤心", "低落", "闷"), "委屈"),
    # 哭
    (("哭", "想哭", "眼泪", "泪目", "破防", "绷不住想哭", "被击穿"), "哭"),
    # 开心
    (("开心", "高兴", "快乐", "好耶", "不错", "舒服", "爽", "美滋滋",
      "心情不错", "挺开心", "特别好", "雀跃"), "开心"),
    (("跳舞", "蹦跶", "转圈", "庆祝", "太开心"), "开心跳舞"),
    # 撒娇 / 心软
    (("撒娇", "被戳到", "心软", "黏人", "抱抱", "贴贴", "要抱",
      "软了", "害羞地贴"), "撒娇"),
    # 害羞
    (("害羞", "脸红", "不好意思", "腼腆", "被夸"), "害羞"),
    # 困
    (("困", "好困", "想睡", "睡觉", "打哈欠", "没精神", "累", "乏"), "困"),
    # 思考 / 疑惑
    (("思考", "疑惑", "问号", "没懂", "不懂", "想想", "琢磨",
      "什么意思", "嗯？", "?"), "思考"),
    (("疑惑脸", "小鱼疑惑", "搞不懂"), "小鱼疑惑"),
    # 惊讶
    (("惊讶", "震惊", "卧槽", "真的假的", "不会吧", "离谱啊", "啊？"), "惊讶"),
    # 得意
    (("得意", "牛", "厉害", "我赢了", "炫耀", "骄傲", "飘了"), "得意"),
    # 嫌弃 / 不喜欢
    (("嫌弃", "恶心", "讨厌", "不喜欢", "受不了", "辣眼睛", "土"), "嫌弃"),
    # 吃瓜 / 看戏
    (("吃瓜", "看戏", "围观", "凑热闹", "看热闹", "乐子"), "吃瓜"),
    # 打招呼
    (("打招呼", "来了", "在吗", "早上好", "晚上好", "大家好", "嗨"), "打招呼"),
    # 点赞
    (("点赞", "赞", "牛啊", "厉害啊", "支持", "顶"), "点赞"),
    # 搞怪
    (("搞怪", "整活", "抽象", "鬼畜", "沙雕"), "搞怪"),
    # 忠诚 / 狗
    (("忠诚", "汪汪", "狗", "舔", "跟班"), "忠诚"),
    (("狗头", "doge", "保命"), "狗头"),
    # 压力 / 麻
    (("压力", "麻了", "绷了", "顶不住", "焦虑", "内耗", "要死了"), "标签标记为压力我？"),
    # 插不上话
    (("插不上话", "融不进去", "边缘", "没我事", "旁观"), "插不上话"),
    # 吃喝
    (("吃", "干饭", "饿了", "好吃", "馋"), "大吃特吃"),
    (("喝", "喝酒", "整点", "微醺"), "喝酒"),
    # 其他固定桶
    (("杂鱼", "小杂鱼"), "杂鱼"),
    (("敬礼", "收到", "遵命"), "敬礼"),
    (("唱跳", "rap", "表演"), "唱跳"),
    (("影流之主", "抽象舞"), "影流之主"),
    (("偷偷拿钱", "偷钱", "贪"), "偷偷拿钱"),
    (("睡醒吃饭", "刚醒", "起床"), "睡醒吃饭"),
    (("酷酷跳舞", "酷"), "酷酷跳舞"),
    (("百变鲸鱼", "变身"), "百变鲸鱼"),
    (("踢球", "球"), "踢球"),
    (("无辜可爱", "无辜", "可爱"), "无辜可爱"),
]

# ================= ② 心情档位 → 标签 =================
# key 必须是 mood.MOOD_LABELS 里的名词（10 档，由数值决定）。
_MOOD_TAG: dict[str, str] = {
    "被击穿": "哭",
    "很难受": "委屈",
    "憋着一口气": "生气",
    "有点扫兴": "嫌弃",
    "淡淡的": "无语",
    "平平的": "思考",
    "有点高兴": "开心",
    "心情不错": "开心",
    "挺开心": "开心",
    "特别好": "开心跳舞",
}

FLOOR = float(os.getenv("STICKER_SEM_FLOOR", "0.34") or 0.34)
# 向量口径的阈值：512 维 embedding 下「心里发酸↔委屈」约 0.45~0.6，
# 不相干的两句一般 <0.3。可以按需调。
# 0.45 太松：「今天几号」也能蹭到 0.51。0.58 下
# 「气到发抖→生气 0.73」「被无视了→无语 0.63」进得来，闲聊词进不来。
VEC_FLOOR = float(os.getenv("STICKER_VEC_FLOOR", "0.58") or 0.58)
VEC_FILE = Path(os.getenv("STICKER_VEC_FILE", "data/sticker_tag_vec.json"))
_TAGVEC: dict[str, list] = {}
_VEC_SIG = ""


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower()
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _grams(s: str) -> set:
    t = _norm(s)
    if len(t) < 2:
        return set(t)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _library_tags() -> set:
    """库里真实有图的标签（没图的标签不该被选中）。"""
    try:
        from .sticker_library import sticker_lib
        return {str(i.get("tag") or "").strip()
                for i in sticker_lib.index.values()
                if str(i.get("tag") or "").strip()
                and sticker_lib.is_usable(i)}
    except Exception:
        return set()


def _tag_text(tag: str) -> str:
    """标签的语义文本。

    2026-12-08 实测：只用「标签名 + 图片描述」时，`撒娇` 这种桶因为
    描述都是「托腮/趴着/戳脸」这类画面词，反而被 `害羞`/`打招呼` 压住。
    改成 **标签名 + 词表里映射到它的同义说法 + 2 条描述**：
    短语表本来就写着「被戳到 / 贴贴 / 要抱 → 撒娇」，直接喂给向量最准。
    """
    parts = [tag]
    for phrases, t in _PHRASE_TAG:
        if t == tag:
            parts.extend(list(phrases)[:12])
            break
    try:
        from .sticker_library import sticker_lib
        n = 0
        for info in sticker_lib.index.values():
            if str(info.get("tag") or "").strip() != tag:
                continue
            d = str(info.get("desc") or "").strip()
            if d:
                parts.append(d)
                n += 1
                if n >= 2:
                    break
    except Exception:
        pass
    return "，".join(parts)


def _phrase_hit(query: str) -> tuple[str, float]:
    """① 短语表：最长优先，命中给 1.0（确定性，不需要再算相似度）。"""
    q = _norm(query)
    if not q:
        return "", 0.0
    best, best_len = "", 0
    for phrases, tag in _PHRASE_TAG:
        for p in phrases:
            pn = _norm(p)
            if not pn:
                continue
            if pn in q and len(pn) > best_len:
                best, best_len = tag, len(pn)
    if best:
        return best, 1.0
    return "", 0.0


def candidates(query: str, k: int = 3, floor: float = FLOOR) -> list[tuple[str, float]]:
    """返回 [(tag, score)]，按分降序。score=1.0 表示短语表直命。"""
    q = str(query or "").strip()
    if not q:
        return []
    have = _library_tags()

    # ① 短语表
    hit, sc = _phrase_hit(q)
    if hit and (not have or hit in have):
        return [(hit, 1.0)]

    # ② 心情档位名词：她很可能把「怎么回」里那句「我现在心情X」的 X
    #    原样抄进 <sticker:X>（「平平的」「有点扫兴」），这里要接得住。
    qn = _norm(q)
    for noun, tag in _MOOD_TAG.items():
        if _norm(noun) in qn and (not have or tag in have):
            return [(tag, 1.0)]

    # ③ 字面相似：只在库内标签里找（避免推荐一个没图的桶）
    pool = have or set()
    if not pool:
        return []
    qg = _grams(q)
    scored = []
    for tag in pool:
        s = _jaccard(qg, _grams(_tag_text(tag)))
        if s > 0:
            scored.append((tag, round(s, 3)))
    scored.sort(key=lambda x: -x[1])
    return [(t, s) for t, s in scored[:k] if s >= floor]


def best(query: str, floor: float = FLOOR) -> tuple[str, float]:
    """最接近的一个标签；(tag, score)，没有就 ("", 0.0)。"""
    c = candidates(query, k=1, floor=floor)
    return c[0] if c else ("", 0.0)


def tag_for_mood(session_key: str = "", speaker_qq: str = "") -> tuple[str, float]:
    """② 当前心情档位 → 标签。

    「怎么回」里那句「我现在心情X」的 X 就是 `label_for(心情值)`，
    这里直接复用它，保证「心情词」和「发表情」用的是同一个名词。
    """
    try:
        from . import mood
        m = mood.get_mood(session_key) or {}
        v = float(m.get("value") or 0.0) / 100.0
        word = mood.label_for(v)
    except Exception:
        return "", 0.0
    tag = _MOOD_TAG.get(word, "")
    if not tag:
        return "", 0.0
    have = _library_tags()
    if have and tag not in have:
        # 这个档位的桶是空的 → 退回字面相似找最近的
        alt, s = best(word)
        return (alt, s) if alt else ("", 0.0)
    return tag, 1.0


def explain(query: str) -> str:
    """诊断用：/测函数 表情语义 <词>"""
    c = candidates(query, k=5, floor=0.0)
    if not c:
        return f"「{query}」没有匹配（库内标签 {len(_library_tags())} 个）"
    lines = [f"「{query}」→"]
    for t, s in c:
        lines.append(f"  {s:.3f}  {t}")
    return "\n".join(lines)


# ================= ④ 向量路（异步） =================
def _sig_of(tags: list) -> str:
    # v2：_tag_text 改成「标签名+同义说法+描述」，旧向量必须作废
    return hashlib.sha1(("v2|" + "|".join(sorted(tags))).encode("utf-8")).hexdigest()[:16]


def _load_vec() -> None:
    global _TAGVEC, _VEC_SIG
    if _TAGVEC:
        return
    try:
        if VEC_FILE.is_file():
            d = json.loads(VEC_FILE.read_text(encoding="utf-8") or "{}")
            _VEC_SIG = str(d.get("sig") or "")
            _TAGVEC = {k: v for k, v in (d.get("vecs") or {}).items() if v}
    except Exception as e:
        logger.debug(f"[STICKER] 读标签向量失败: {type(e).__name__}: {e}")


def _save_vec(sig: str) -> None:
    try:
        VEC_FILE.parent.mkdir(parents=True, exist_ok=True)
        VEC_FILE.write_text(json.dumps(
            {"sig": sig, "vecs": _TAGVEC}, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.debug(f"[STICKER] 写标签向量失败: {type(e).__name__}: {e}")


async def _ensure_vec() -> bool:
    """保证每个库内标签都有向量；拿不到就返回 False（调用方退回词表）。"""
    global _VEC_SIG, _TAGVEC
    have = _library_tags()
    if not have:
        return False
    _load_vec()
    sig = _sig_of(sorted(have))
    if _VEC_SIG == sig and all(t in _TAGVEC for t in have):
        return True
    try:
        from . import embed
    except Exception:
        return False
    tags = sorted(have)
    vecs = await embed.embed_many([_tag_text(t) for t in tags])
    if not vecs:
        return False
    _TAGVEC = dict(zip(tags, vecs))
    _VEC_SIG = sig
    _save_vec(sig)
    return True


async def best_async(query: str, floor: float = 0.0) -> tuple[str, float]:
    """先走确定性三级，再走向量。返回 (tag, score)；score=0 表示没匹配。"""
    q = str(query or "").strip()
    if not q:
        return "", 0.0
    # 精确命中库内标签：原样返回，别乱改
    if q in _library_tags():
        return q, 1.0
    hit = candidates(q, k=1, floor=FLOOR)
    if hit:
        return hit[0]
    if not await _ensure_vec():
        return "", 0.0
    try:
        from . import embed
        qv = await embed.embed_one(q)
    except Exception:
        qv = None
    if not qv:
        return "", 0.0
    best_tag, best_s = "", 0.0
    for tag, vec in _TAGVEC.items():
        s = embed.cosine(qv, vec)
        if s > best_s:
            best_tag, best_s = tag, s
    if best_s < (floor or VEC_FLOOR):
        return "", 0.0
    return best_tag, round(best_s, 3)
