# services/group_roster.py
"""
群成员名册：拉一次、缓存住、按名字找人。

为什么要单独一个模块：
  · 发消息时的「真 @」（aura_logic.expand_mentions）要成员列表
  · 模型自己想查人（[[WHO|小强]]）也要成员列表
  两处都需要「拉一次就缓存」——群里有 200 人时，每条 @ 都拉一遍又慢又费流量，
  NapCat 那边也会被打爆。

找人规则（宁可找不到，也不 @ 错人）：
  1. 纯数字 → 当 QQ 号
  2. 精确命中群名片/昵称/去括号名/档案昵称/档案别名
  3. 前缀命中
  4. 子串命中
  5. 同音兜底（2026-12-02，需 pypinyin）：「小京鱼」→「小鲸鱼」
     只在 2~4 全空时走，且**必须唯一**（同音重名一律不认）
  只有**唯一候选**才会被 @，重名一律返回空。
"""
from core import tuning
import os
import re
import time

try:  # 允许脱离 nonebot 单独跑脚本
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

CACHE_TTL = tuning.f("ROSTER_TTL")   # 名册缓存 10 分钟

_CACHE: dict = {}          # gid -> (ts, members)
_BRACKET_TAIL = re.compile(r"\s*[（(【\[]\s*[^）)】\]]*[）)】\]]\s*$")


async def members_of(bot, group_id, ttl: float = 0) -> list:
    """拿群成员列表（带缓存）。拉失败返回旧缓存或空列表，绝不抛异常。"""
    gid = str(group_id or "")
    if not gid or bot is None:
        return []
    ttl = ttl or CACHE_TTL
    hit = _CACHE.get(gid)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        members = await bot.get_group_member_list(group_id=int(gid))
    except Exception as e:
        logger.warning(f"[ROSTER] 拉群 {gid} 成员失败: {type(e).__name__}: {e}")
        return hit[1] if hit else []
    members = list(members or [])
    _CACHE[gid] = (time.time(), members)
    logger.info(f"[ROSTER] 群 {gid} 名册已刷新（{len(members)} 人）")
    return members


# 她在每个群里的**群名片**（2026-12-05）
# 真机：群友引用她的消息 / 转述「消息被大肥鱼吃掉」，她把自己当第三人，
# 回「你跟大肥鱼说的」。根因是提示里从来没说「你在本群叫什么」。
# 这里单独缓存一份（TTL 30 分钟），供 _where_section 每轮注入。
_SELF_CARD: dict = {}      # gid -> (ts, card)
SELF_CARD_TTL = 1800.0


async def note_self_card(bot, group_id, ttl: float = 0) -> str:
    """拉一次「她在这个群的群名片」并缓存。失败静默，绝不抛异常。"""
    gid = str(group_id or "")
    if not gid or bot is None:
        return ""
    hit = _SELF_CARD.get(gid)
    if hit and time.time() - hit[0] < (ttl or SELF_CARD_TTL):
        return hit[1]
    try:
        sid = int(str(getattr(bot, "self_id", "") or ""))
    except Exception:
        return hit[1] if hit else ""
    if not sid:
        return hit[1] if hit else ""
    try:
        info = await bot.get_group_member_info(group_id=int(gid), user_id=sid,
                                               no_cache=True)
    except Exception as e:
        logger.debug(f"[ROSTER] 取自己群名片失败 {gid}: {type(e).__name__}: {e}")
        return hit[1] if hit else ""
    card = str((info or {}).get("card") or "").strip() or \
        str((info or {}).get("nickname") or "").strip()
    if card:
        _SELF_CARD[gid] = (time.time(), card)
        logger.info(f"[ROSTER] 群 {gid} 里她自己的群名片：{card}")
    return card or (hit[1] if hit else "")


def self_card(group_id) -> str:
    """同步读缓存（提示拼装是同步的）。"""
    hit = _SELF_CARD.get(str(group_id or ""))
    return hit[1] if hit else ""


def invalidate(group_id: str = "") -> None:
    """群成员变了 / 手动改档案后清缓存。传空则全清。"""
    if group_id:
        _CACHE.pop(str(group_id), None)
    else:
        _CACHE.clear()


def _names(m: dict) -> list:
    """一个人的所有可叫法：群名片 / 昵称 / 去括号名 / 档案昵称 / 档案别名。"""
    out = []
    for raw in (m.get("card"), m.get("nickname")):
        s = str(raw or "").strip()
        if not s:
            continue
        out.append(s)
        cleaned = _BRACKET_TAIL.sub("", s).strip()
        if cleaned and cleaned != s:
            out.append(cleaned)

    qq = str(m.get("user_id") or "")
    if qq:
        try:
            from . import profiles
            p = profiles.get_profile(qq)
            for key in ("call_name", "nickname"):
                v = str(p.get(key) or "").strip()
                if v:
                    out.append(v)
            for a in (p.get("aliases") or []):
                a = str(a or "").strip()
                if a:
                    out.append(a)
        except Exception:
            pass

    seen, uniq = set(), []
    for n in out:
        if n and n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def find(members: list, query: str, limit: int = 5, strict: bool = True) -> list:
    """
    按名字/QQ 找人。返回 [成员 dict, ...]，按「精确 > 前缀 > 子串」排序。
    找不到返回空列表。

    strict（默认 True）：**名字重名时不猜**。
      2026-12-07 用户：「群友把称呼改成和我一样的老大，她可能分不清」——
      以前 exact 命中多个照样返回，调用方 `find(..., limit=1)` 取第一个，
      可能 @ 到冒名的人 / 把话安到错的人头上。
      现在 strict 下命中多个就返回空（宁可找不到，也不认错人）；
      要「列出所有同名的人」的调用方（WHO 查询）传 strict=False。
    """
    q = str(query or "").strip().lstrip("@＠").strip()
    # 模型常把群聊标签写成「@QQ4966」→ 先剥掉 QQ 前缀再按尾号/名字找
    q = re.sub(r"^QQ\s*(?=\d)", "", q, flags=re.IGNORECASE).strip()
    if not q:
        return []
    if re.match(r"^\d{5,12}$", q):
        return [m for m in (members or []) if str(m.get("user_id") or "") == q][:limit]

    ql = q.lower()
    exact, prefix, sub = [], [], []
    for m in members or []:
        names = _names(m)
        if not names:
            continue
        lowered = [n.lower() for n in names]
        if ql in lowered:
            exact.append(m)
        elif any(n.startswith(ql) for n in lowered):
            prefix.append(m)
        elif any(ql in n for n in lowered):
            sub.append(m)
    hit = exact or prefix or sub
    if hit:
        if strict and len(hit) > 1:
            _names0 = "、".join(label(m) for m in hit[:4])
            logger.info(f"[ROSTER] 「{q}」命中 {len(hit)} 人（{_names0}），重名不猜")
            return []
        return hit[:limit]

    # 3.5) 3~4 位尾号（2026-12-03）：群聊标签就是「名字(4966)」，模型会把
    #      尾号当 QQ 号传进来。只认**唯一**命中 —— 同尾号多人时宁可找不到，
    #      也不 @ 错人（本模块第一原则）。
    if re.fullmatch(r"\d{3,4}", q):
        tail = [m for m in (members or [])
                if str(m.get("user_id") or "").endswith(q)]
        if len(tail) == 1:
            return tail[:limit]
        if len(tail) > 1:
            logger.info(f"[ROSTER] 尾号 {q} 命中 {len(tail)} 人，不猜")
        return []

    # 4) 同音兜底（2026-12-02）：小京鱼 → 小鲸鱼。
    #    只在**前三档全空**时才走，且**必须唯一** —— 同音重名一律不认，
    #    宁可找不到，也不 @ 错人（这是本模块第一原则）。
    #    拼音不可用（没装 pypinyin）时 same_sound 恒 False，行为退回原三级。
    try:
        from .gloss import same_sound
        hom = [m for m in (members or [])
               if any(same_sound(q, n) for n in _names(m))]
    except Exception:
        hom = []
    if len(hom) == 1:
        m = dict(hom[0])
        m["_match"] = "homophone"      # 日志/排查用：这一条是靠同音认出来的
        logger.info(f"[ROSTER] 同音认人：「{q}」→ {m.get('card') or m.get('nickname')}")
        return [m]
    return []


def dup_names(group_id) -> list:
    """本群里**重名**的人：`[(名字, ["老大(9746)", "老大(8777)"]), ...]`。

    2026-12-07 用户：「如果档案找到有人的称呼一样，用尾号/QQ 确认是谁」——
    不是只针对「老大」这个词，任何名字（群名片/昵称）撞了都要提示。
    只读缓存，不拉接口（提示拼装是同步的）。
    """
    hit = _CACHE.get(str(group_id or ""))
    members = (hit[1] if isinstance(hit, (tuple, list)) and len(hit) > 1 else []) or []
    seen: dict = {}
    for m in members:
        if not isinstance(m, dict):
            continue
        for raw in (m.get("card"), m.get("nickname")):
            # 2026-12-07：昵称里常带零宽字符（两个「老大」肉眼一样、字符串不等），
            # 不清洗就永远检测不到重名。
            try:
                from .text import clean_name as _cn
                n = _cn(raw)
            except Exception:
                n = str(raw or "").strip()
            # 单字 / 纯符号（「。」「🐟」）重名太常见，提示了只会变噪音
            if len(n) < 2 or not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", n):
                continue
            bucket = seen.setdefault(n, [])
            if m not in bucket:
                bucket.append(m)
    out = []
    for n, ms in seen.items():
        if len({str(x.get("user_id") or "") for x in ms}) > 1:
            out.append((n, [label(x) for x in ms][:4]))
    return out


def label(m: dict) -> str:
    """`小强(1234)` —— 和群聊上下文里的标签格式保持一致。"""
    qq = str(m.get("user_id") or "")
    name = str(m.get("card") or m.get("nickname") or qq or "某人").strip()
    return f"{name}({qq[-4:]})" if len(qq) >= 4 else name
