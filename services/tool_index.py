# services/tool_index.py
"""工具检索索引：和记忆语料完全分开的一份「工具文档库」。

2026-11-30 用户：「工具做 RAG 检索动态调用，要和现有语料分开构建，工具用单独的。」
所以这里只做三件事，不读任何用户内容：

  · 建：工具文档（描述 + 别名 + 触发词）按 `TOOLS_SPEC` 指纹懒建索引，
        注册表变了才重建；常驻内存、不落盘、不增量写库；
  · 查：词面分（别名 ×3 / 触发词 ×2 / 描述二元组 ×1）+ 全库 IDF 加权。
        IDF 在全量工具上算，不受本轮「可用性过滤」影响 —— 否则同一句话
        在两轮里排出不同名次；
  · 降级：索引建不起来 / 打分出错 → 退回纯词面序，检索挂了不许影响聊天。

调用方（llm.tools_for）负责 scope / 黑名单 / 可用性过滤和协议工具常挂，
这里只回答「给定的候选里，哪几个跟这句话最相关、各几分」。
"""
import math
import re
from collections import defaultdict

_ASCII_RE = re.compile(r"[a-z0-9_]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
# 检索停用词：这些二元组几乎每句都有，留着只会把无关工具顶上来
# （「今天运势怎么样」曾因此给 set_call 加分：它的描述里有「怎么叫」）。
_STOP = {
    "怎么", "什么", "这个", "那个", "这些", "那些", "一下", "时候", "可以",
    "一个", "我们", "你们", "他们", "自己", "东西", "就是", "还是", "不是",
    "没有", "如果", "因为", "所以", "但是", "然后", "现在", "知道", "帮我",
    "给我", "告诉", "觉得", "应该", "真的", "有点", "这样", "那样",
}

# 工具名别名（×3）。没列的工具只靠触发词和描述词打分，不会挂不上。
_ALIAS = {
    "sing": "唱歌 点歌 来一首",
    "remember": "记住 记一下 帮我记",
    "recall": "回忆 记忆 想起来 上次 之前 旧档 档案库 图书馆 网页",
    "vision_source": "图片出处 以图搜图 这图哪来的",
    "video_understand": "视频内容 看懂视频",
    "web_fetch": "网页 链接 搜索 查资料",
    # 2026-12-07：open_link 以前两个表里都没有，链接消息里它一分都拿不到，
    # 于是「【标题】https://b23.tv/xxx 总结一下」这轮它根本没进候选，
    # 她只能硬答「b站短链这边不认」。
    "open_link": "链接 网址 打开链接 看看这个 总结视频",
    "video_summary": "看视频 视频总结 视频讲了什么 总结视频",
    # 2026-12-07：群管理三件套以前只在 _ADMIN_ALWAYS 里无条件挂，
    # 检索表里没有 → 「禁言」搜出来是 napcat_help（让模型自己去查 API）。
    "mute_member": "禁言 闭嘴 关小黑屋",
    "unmute_member": "解禁 放出来 解除禁言",
    "set_member_title": "头衔 称号 群名片",
    "profile_card": "档案卡 印象卡 资料卡",
    "profile_update": "改档案 更新档案",
    "profile_search": "档案 好感 关系 印象 谁喜欢",
    "set_call": "称呼 怎么叫 外号 改称呼",
    "lore_add": "设定 世界观 设定集",
    "sticker_save": "表情包 存表情 收藏表情",
    "daily_luck": "运势 抽签 运气 吉凶",
    "girls_2d": "二次元图片 来张图 涩图 美少女",
    "rollpig": "摇猪 小猪 抽小猪 猪猪 骰子 随机数",
    "steam_judge": "steam 游戏评测 值不值",
    # 2026-12-04：用户说「给我p一张手枪图」时 petpet 完全没进候选 ——
    # 别名里只有「摸摸/摸头」，模型根本没看到这个工具，只能回「P图我不会」。
    # 2026-12-05：反过来又踩了另一头 —— 「摸摸头/贴贴」这类亲昵说法也命中，
    # 她就现场做一张头像表情包。用户要求「只有我要求 p 再 p」，
    # 所以别名只留「明确要做图」的说法。
    "petpet": "头像表情包 P图 做表情 表情包",
    "api_usage": "额度 用量 花费 token",
    "hash_decode": "哈希 md5 base64 解码 解密",
    "chat_switch": "安静 休息 别说话",
    "tarot_draw": "塔罗 塔罗牌 占卜 抽牌",
    "tarot_today": "今天塔罗 塔罗总结 今日塔罗 谁抽了塔罗",
    "ask_user": "问一下 确认 选项 需要你选 等你回复",
}

# 触发词（×2）。
_KEYWORDS = {
    "sing": "唱 歌 来一首 唱一个 点播",
    "remember": "记住 别忘 记下来 帮我记",
    "recall": "记得 还记得 说过 提过 回想",
    "vision_source": "出处 哪来的 搜图 识别 什么图",
    "video_understand": "视频 看看 解析 讲了什么",
    "web_fetch": "搜 查 找 链接 网址 资料 新闻",
    "open_link": "链接 网址 url http b23 抖音 b站 哔哩 视频 总结一下 打开",
    "video_summary": "视频 总结 画面 讲了什么",
    "profile_card": "档案 资料 名片 印象",
    "profile_update": "档案 更新 改 补充",
    "profile_search": "档案 好感 关系 印象 熟人 谁 认识 喜欢",
    "set_call": "称呼 叫 外号 别名",
    "lore_add": "设定 世界观 设定集 补充设定",
    "sticker_save": "表情 表情包 存 收藏",
    "daily_luck": "运势 抽签 运气 好运 吉凶",
    "girls_2d": "图 图片 二次元 来一张 美少女",
    "rollpig": "猪 小猪 抽猪 摇 骰子 随机 转",
    "steam_judge": "steam 游戏 评测 好不好玩 值不值",
    # 2026-12-04：把 petpet 支持的 15 个动作全写进触发词。
    # 「手枪」以前不在里面，用户要手枪图时它一分都拿不到。
    # 2026-12-05：去掉「摸/拍/揉/头/贴贴/亲/抱/戳」——这些是日常亲昵词，
    # 不是「要做图」的信号（用户：「只有我要求 p 再 p 才合适」）。
    "petpet": ("P图 表情包 做表情 头像表情 捏 打拳 锤 砸 吸 顶 撕 丢 舔 "
               "追火车 手枪"),
    "api_usage": "额度 用量 花了 多少 token",
    "hash_decode": "哈希 md5 sha base64 解码 解密 编码",
    "chat_switch": "安静 闭嘴 休息 别回",
    "tarot_draw": "塔罗 塔罗牌 占卜 抽一张 牌",
    "tarot_today": "塔罗 今天 今日 总结 抽了 谁",
    "ask_user": "问 确认 选 要不要 行不行",
}

# kind → 加分工具（atmosphere 意图类型透传进工具检索）。
_KIND_BOOST = {
    "ask": ("recall", "web_fetch", "vision_source", "video_understand",
            "profile_card", "api_usage", "hash_decode", "steam_judge", "daily_luck"),
    "command": ("sing", "petpet", "rollpig", "sticker_save", "girls_2d",
                "set_call", "remember", "web_fetch", "daily_luck"),
    # 2026-12-05：倾诉/吐槽轮不再给 petpet 加分（以前「今天好累」也可能
    # 被她做成一张摸头表情包，很突兀）。安慰用表情包就够了。
    "vent": ("sticker_save",),
}

# 建好的索引：{"fp": 指纹, "docs": {工具名: 词集}, "idf": {词: 权重}}
_CACHE: dict = {"fp": None, "docs": {}, "idf": {}}


def words(text: str) -> set:
    """检索用词：英文词 + 中文二元组（「一」「个」这类停用词剔掉）。"""
    t = str(text or "").lower()
    out = set(_ASCII_RE.findall(t))
    for run in _CJK_RE.findall(t):
        for i in range(len(run) - 1):
            w = run[i:i + 2]
            if w not in _STOP:
                out.add(w)
    return out


def _alias_of(spec: dict) -> str:
    """别名：内置表 + 注册时自带的 `_alias`（自己写的工具靠这个进索引）。"""
    name = str((spec.get("function") or {}).get("name") or "")
    return (_ALIAS.get(name, "") + " " + str(spec.get("_alias") or "")).strip()


def _keywords_of(spec: dict) -> str:
    """触发词：内置表 + 注册时自带的 `_keywords`。"""
    name = str((spec.get("function") or {}).get("name") or "")
    return (_KEYWORDS.get(name, "") + " " + str(spec.get("_keywords") or "")).strip()


def _doc_words(spec: dict) -> set:
    fn = spec.get("function") or {}
    return words(str(fn.get("description") or "") + " "
                 + _alias_of(spec) + " " + _keywords_of(spec) + " "
                 + str(spec.get("_examples") or ""))


def trigger_score(query: str, spec: dict) -> float:
    """别名 ×3 / 触发词 ×2 的子串命中分（不含描述词和 kind）。

    「现有工具能不能干这件事」的查重只认这一档：描述里的通用词
    （用户/文本/输出…）在长句上会累出假命中，把新工具全拦住。
    """
    q = str(query or "").lower()
    score = 0.0
    for w in _alias_of(spec).split():
        if w and w in q:
            score += 3
    for w in _keywords_of(spec).split():
        if w and w in q:
            score += 2
    return score


def _fingerprint(corpus: list) -> tuple:
    out = []
    for s in corpus:
        fn = s.get("function") or {}
        out.append((str(fn.get("name") or ""), str(fn.get("description") or ""),
                    str(s.get("_alias") or ""), str(s.get("_keywords") or "")))
    return tuple(sorted(out))


def _ensure(corpus: list) -> dict:
    fp = _fingerprint(corpus)
    if _CACHE["fp"] == fp:
        return _CACHE
    docs = {}
    df = defaultdict(int)
    for s in corpus:
        name = str((s.get("function") or {}).get("name") or "")
        if not name:
            continue
        ws = _doc_words(s)
        docs[name] = ws
        for w in ws:
            df[w] += 1
    n = max(1, len(docs))
    _CACHE["fp"] = fp
    _CACHE["docs"] = docs
    _CACHE["idf"] = {w: math.log(1 + n / c) for w, c in df.items()}
    return _CACHE


def score_parts(query: str, spec: dict, kind: str = "",
                qw=None) -> dict:
    """工具先验分的明细；只解释「为什么排前面」，不替模型做最终选择。"""
    q = str(query or "").lower()
    qw = words(q) if qw is None else qw
    fn = spec.get("function") or {}
    name = str(fn.get("name") or "")
    trigger = trigger_score(query, spec)
    desc = len(qw & words(fn.get("description") or ""))
    kind_boost = (1.5 if (trigger + desc) > 0 and kind
                  and name in _KIND_BOOST.get(kind, ()) else 0.0)
    return {
        "trigger": round(float(trigger), 3),
        "desc": int(desc),
        "kind_boost": round(float(kind_boost), 3),
        "total": round(float(trigger + desc + kind_boost), 3),
    }


def _score(query: str, qw: set, spec: dict, kind: str) -> float:
    """别名词 ×3、触发词 ×2、描述词 ×1，意图 kind 再补一点。

    别名/触发词按「子串」命中（中文单字如 查/摸/唱 才有用），
    描述词用二元组求交（避免「一」「个」这类单字噪声）。
    """
    return float(score_parts(query, spec, kind, qw=qw)["total"])


def search(items: list, query: str, kind: str = "",
           corpus=None) -> tuple:
    """给候选工具打分排序，返回 ([(原序, spec, 分)], "idf"|"lex")。

    items：本轮过滤后的候选 [(原序, spec)]；
    corpus：全量工具（算 IDF 用）；不传就只看候选本身。
    """
    q = str(query or "").lower()
    qw = words(q)
    base = [(i, s, _score(q, qw, s, kind)) for i, s in items]
    lex = sorted(base, key=lambda it: (-it[2], it[0]))
    if not qw:
        return lex, "lex"
    try:
        idx = _ensure(list(corpus if corpus is not None
                           else [s for _, s in items]))
        docs, idf = idx["docs"], idx["idf"]
        out = []
        for i, s, sc in base:
            name = str((s.get("function") or {}).get("name") or "")
            ws = docs.get(name) or _doc_words(s)
            out.append((i, s, sc + sum(idf.get(w, 0.0) for w in qw & ws)))
        return sorted(out, key=lambda it: (-it[2], it[0])), "idf"
    except Exception:
        return lex, "lex"


def search_scored(items: list, query: str, kind: str = "",
                  corpus=None) -> tuple:
    """和 search 同序，但多带一份明细：[(原序, spec, 总分, detail)]。

    只给调用方做候选解释/日志；最终用哪个工具仍由主 LLM 决定。
    """
    ranked, src = search(items, query, kind, corpus=corpus)
    q = str(query or "").lower()
    qw = words(q)
    out = []
    for i, s, sc in ranked:
        p = score_parts(q, s, kind, qw=qw)
        p["idf"] = round(max(0.0, float(sc) - float(p["total"])), 3)
        p["total"] = round(float(sc), 3)
        out.append((i, s, float(sc), p))
    return out, src
