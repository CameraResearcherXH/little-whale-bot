# services/tarot_tool.py
"""塔罗牌工具（`plugins/third/tarot/plugin.toml` 里的 handler）。

上游是 Yunzai-Bot 的「塔罗牌v3.js」（AirPortal 分享包，出处见插件目录 UPSTREAM.md）：
22 张大阿卡纳、正/反位随机、每人每天一张。这里重写成 NoneBot2 工具：

- 牌义写进代码，牌面图放 `data/tarot/MajorArcana/N.png`；没有图也能抽，只是不发图；
- 不自己发消息：牌面图走 bot.send，被 hold 拦成待发编号，由模型决定发不发；
- 抽牌结果回给模型，由她按人格自己组织语言，不照抄牌义。
"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

DATA_DIR = Path("data") / "tarot"
IMG_DIR = DATA_DIR / "MajorArcana"
LIMIT_FILE = DATA_DIR / "daily.json"
PER_DAY = 1

CARDS = [
    {"name": '愚者(The Fool)',
     "upright": '从零开始；好赌运；不墨守成规；追求新奇的梦想；冒险；放浪形骸；艺术家的气质；异于常人；直攻要害、盲点；爱情狩猎者；爱情历经沧桑；不拘形式的自由恋爱',
     "reversed": '不安定；孤注一掷会失败；缺乏责任感；损失；脚跟站不稳；堕落；没发展；没计划；走错路；行为乖张；轻浮的恋情；感情忽冷忽热；不安定的爱情之旅'},
    {"name": '魔术师(The Magician)',
     "upright": '好的开始；具独创性；有发展的；新计划成功；想像力丰富或有好点子；有恋情发生；拥有默契良好的伴侣；有新恋人出现；值得效仿的对象出现',
     "reversed": '失败；优柔寡断；才能平庸；有被欺诈的危险；技术不足；过于消极；没有判断力；缺乏创造力；爱情没有进展'},
    {"name": '女祭司(The High Priestess)',
     "upright": '知性、优秀的判断力；具洞察力及先见之明；强大的战斗意志；冷静的统率力；学问、研究等精神方面幸运；独立自主的女性；柏拉图式的爱情；有心灵上交往至深的友人；冷淡的恋情',
     "reversed": '无知、缺乏理解力；研究不足；不理性的态度；自我封闭；神经质；洁癖；与女性朋友柒争执；对人冷淡；晚婚或独身主义；没有结果的单相思；气色不好；不孕'},
    {"name": '皇后(The Empress)',
     "upright": '繁荣；丰富的感情和包容力；艺术才能；从事以女性为对象的工作；优雅的生活；财运佳；众所瞩目；女性魅力倍增；会开花结果的恋情；被爱的充实感；结婚；生产',
     "reversed": '没有成就；深感迷惑内心动摇；傲慢；因虚荣而自取灭亡；自负、任性让人不愿接近；浪费和损失；过度保护；缺乏上进心；计划延迟达成；倦怠期；嫉妒心强；不良的男女关系；怀孕无望'},
    {"name": '皇帝(The Emperor)',
     "upright": '以坚强的意志力及手腕获致成功；富裕和力量；有责任感；良好的处理能力；具领导能力；男性的思考；坚持到底；虽有点专制却值得信赖；条件诱人的提亲；与年长者恋爱',
     "reversed": '不成熟；意志薄弱；虚有其表；看不清现实；欠缺实务能力；因傲慢而招人反感；工作过度；固执；没有经济基础；没有好对象；苦恋结束；勉强的感情'},
    {"name": '教皇(The Hierophantor the Pope)',
     "upright": '受人信赖；有贵人相助；贡献；受上司重视；能胜任工作；拥有一颗温柔的心；受惠于有益的建言；接触宗教的事物大吉；与年长的异性有缘；良缘；深情宽大的爱；有结良缘的机会',
     "reversed": '没信用；没有贵人相助；孤立无援；不受欢迎的好意；依赖心是最大的敌人；太罗嗦而讨人厌；碍于私情而无法成功；心胸狭窄；得不到亲人的谅解的恋情；彼此过于关心；缘分浅薄的恋情'},
    {"name": '恋人(The Lovers)',
     "upright": '幸运的结合；有希望的将来；有共同做事的伙伴；与人合作或社团活动；敏感决定前进之路的好时机；有意气相投的朋友；爱情机会将到来；罗曼蒂克的恋情；爱的预感',
     "reversed": '分离；消解；不合作的态度；眼花缭乱；没有满意的成果；无法持续；退休；妨碍；血气方刚；多情的人；分手；冷漠的爱；背信；逃避爱情；短暂的恋情'},
    {"name": '战车(The Chariot)',
     "upright": '前进必胜；先下手为强；独立；起程；在颠簸中仍有好成绩；活泼；有野心；以速度取胜；有开拓精神；握有指挥权；战胜敌手；富行动力的恋情；恋爱的胜利者',
     "reversed": '失败；丧失战斗意志；状态不佳；挫折；性子过急为失败之因；不感兴趣；效率不佳；资金运转困难；无奋斗精神；有强劲敌手进入；被拒绝；因怯懦而使恋情不顺'},
    {"name": '力量(Strength)',
     "upright": '不屈不挠的精神；将不可能化为可能的意志力；全力以赴；突破难关；坚强的信念和努力；挑战已知危险的勇气；神秘的力量；旺盛的斗志；轰轰烈烈的恋情；克服困难的真实爱情',
     "reversed": '疑心病；犹豫不决；实力不足；无忍耐力；危险的赌注；勉强为之而适得其反；丧失自信；喜欢故弄玄虚；体力不足；自大自负；误用力气'},
    {"name": '隐士(The Hermit)',
     "upright": '智能与卓越见解；不断地追求更高层次的东西；思虑周密；冷静沉着；不多言；接触知性事物吉；正中核心的建言；活动慢慢进行较有成果；出局；追求柏拉图式的爱情；暗中的爱情',
     "reversed": '一视同仁；不够通融；不专心易生错误；过分警戒，无法顺利进行；秘密泄漏；过于固执不听别人的意见；孤独；动机不单纯；因怨言及偏 见招人嫌；轻浮的爱情；怀疑爱情'},
    {"name": '命运之轮(The Wheel of Fate)',
     "upright": '机会到来；随机应变能力佳；好运；转换期；意想不到的幸运；升迁有望；变化丰富；好时机；宿命的相逢；一见钟情；幸运的婚姻；富贵的身份',
     "reversed": '低潮期；时机未到；评估易出错；时机不好；没有头绪；处于劣势；生活艰苦；情况恶化；计划停滞需要再等待；失恋；短暂的恋情；易错 失良机；不敌诱惑；爱情无法持久'},
    {"name": '正义(Justice)',
     "upright": '公正；严正的意见；良好的均衡关系；严守中立立场；凡事合理化；身兼两种工作；协调者；与裁判、法律相关者；表里一致的公正人物；以诚实之心光明正大地交往；彼此能获得协调',
     "reversed": '不公正；不平衡；不利的条件；偏颇；先入为主的观念；偏见与独断；纷争、诉讼；问心有愧；无法两全；天平两边无法平衡；性格不一致 ；无视于社会道德观的恋情；偏爱'},
    {"name": '倒吊人(The Hanged Man)',
     "upright": '接受考验；无法动弹；被牺牲；有失必有得；从痛苦的体验中获得教训；过度期；不贪图眼前利益；浴火重生；多方学习；奉献的爱；明知辛苦但全力以赴',
     "reversed": '无谓的牺牲；折断骨头；有噩运、居于劣势；任性妄为；不努力；变得没有耐性；利己主义者；受到惩罚 ；无偿的爱；缺乏共同奋斗的伙伴'},
    {"name": '死神(Death)',
     "upright": '失败；毁灭之日将近；损害继续延续；失业；进展停滞；交易停止；为时已晚；停滞状态；生病或意外的暗示；味如嚼蜡的生活；不幸的恋情；恋情终止；彼此间有很深的鸿沟；别离',
     "reversed": '起死回生的机会；脱离低迷期；改变印象；回心转意再出发；挽回名誉；奇迹似地康复；突然改变方针；已经死心的 事有了转机；斩断情丝，重新出发'},
    {"name": '节欲(Temperance)',
     "upright": '单纯化；顺畅；交往平顺；两者相融顺畅；调整；彼此交换有利条件；平凡中也有重要的契机；平顺的心境；纯爱；从好感转为爱意；深爱',
     "reversed": '消耗；每节制的损耗，对身心产生不好的影响；疲劳；不定性的工作；缺乏调整能力；下降；浪费；不要与人 合作；不融洽；爱情的配合度不佳'},
    {"name": '恶魔(The Devil)',
     "upright": '被束缚；堕落；恶魔的私语；卑躬屈膝；欲望的俘虏；荒废的生活；举债度日；病魔入侵；夜游过多；不可告人的事；恶意；不可抗拒的诱惑；私密恋情；沉溺于感官刺激之下',
     "reversed": '逃离拘束；长期的苦恼获得解放；斩断前缘；越过难关；暂时停止；拒绝诱惑；舍弃私欲；治愈长期病痛；别离 时刻；如深陷泥沼爱恨交加的恋情'},
    {"name": '塔(The Tower)',
     "upright": '致命的打击；纷争；纠纷不断；与周遭事物对立，情况恶化；意想不到的事情；急病；受牵连；急剧的大变动；信念奔溃；逆境；破产；没有预警，突然分离；破灭的爱；玩火自焚',
     "reversed": '紧迫的状态；险恶的气氛；内讧；即将破灭；急需解决的问题；承受震撼；背水一战；注意刑事问题；因骄傲自大将付出惨痛的代价；状况不 佳；困境；爱情危机；分离的预感'},
    {"name": '星辰(The Star)',
     "upright": '愿望达成；前途光明；充满希望的未来；美好的生活；曙光出现；大胆的幻想；水准提高；新的创造力；想像力；理想的对象；美好的恋情；爱苗滋生',
     "reversed": '挫折、失败；理想过高；缺乏想像力；异想天开；事与愿违；失望；从事不喜欢的工作；好高骛远；情况悲观；不可期待的对象；没 有爱的生活；秘密恋情；仓皇失措'},
    {"name": '月亮(The Moon)',
     "upright": '不安与动摇；心中不平静；谎言；暧昧不明；鬼迷心窍；暗藏动乱；欺骗；终止；不安的爱；三角关系',
     "reversed": '从危险的骗局中逃脱；状况稍为好转；误会冰释；破除迷惘；时间能解决一切；眼光要长远；静观等待；早期发现早期治疗有效；事前察知 危险；对虚情假意的恋情已不在乎'},
    {"name": '太阳(The Sun)',
     "upright": '丰富的生命力；巨大的成就感；人际关系非常好；爱情美满；内心充满了热情和力量；一定能够实现的约定；飞黄腾达；无忧无虑',
     "reversed": '情绪低落；事情失败；朋友的离去和人际关系的恶化；无法安定内心；忧郁孤单寂寞；爱情不顺 利；取消的计划；工作上困难重重'},
    {"name": '审判(Judgement)',
     "upright": '复活的喜悦；开运；公开；改革期；危机解除；决断；荣升；崭露头角；好消息；爱的使者；恢复健康；坦白；复苏的爱；再会；爱的奇迹',
     "reversed": '一败不起；幻灭；离复苏还有很长的时间；不利的决定；不被采用；还未开始就结束了；坏消息；延期；无法决定；虽重新开始，却又 恢复原状；分离、消除；恋恋不舍'},
    {"name": '世界(The World)',
     "upright": '完成；成功；拥有毕生的志业；达成目标；永续不断；最盛期；完美无缺；接触异国，将获得幸运；到达标准；精神亢奋；快乐的结束；模范情侣',
     "reversed": '未完成；无法达到计划中的成就；因准备不足而失败；中途无法在进行；不完全燃烧；一时不顺利；饱和状态；烦恼延续；精神松弛；个人惯用的表现方式；因不成熟而 使情感受挫；合谋；态度不够圆融'},
]


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load_limits() -> dict:
    try:
        d = json.loads(LIMIT_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_limits(d: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = LIMIT_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(LIMIT_FILE)
    except Exception as e:
        logger.debug(f"[TAROT] 写次数失败（不影响抽牌）: {type(e).__name__}: {e}")


def draw_card() -> dict:
    """纯抽牌（无每日限制）：返回 {index, name, upright, position, meaning}。"""
    idx = random.randrange(len(CARDS))
    upright = random.random() < 0.5
    card = CARDS[idx]
    return {
        "index": idx,
        "name": card["name"],
        "upright": upright,
        "position": "正位" if upright else "逆位",
        "meaning": card["upright"] if upright else card["reversed"],
    }


def _name_of(qq: str, gid: str = "") -> str:
    """名字：群聊现场（群名片）优先 → 档案 → QQ 尾号。

    2026-12-03：以前只查 profiles.nickname（QQ 昵称），和群名片对不上，
    塔罗卡片上会出现「下个纪元见~喵」而不是群里叫的「白饭团子」。

    2026-12-04：`/塔罗总结` 是命令入口，TOOL_CTX 里没有 event；
    现在允许调用方显式传 gid，否则总结卡片会全部退回 QQ 昵称。
    """
    q = "".join(ch for ch in str(qq or "") if ch.isdigit())
    # ① 现场里最近用的名字（群名片优先，见 access.display_name）
    try:
        from . import llm, group_scene
        if not gid:
            ev = llm.TOOL_CTX.get("event")
            gid = str(getattr(ev, "group_id", "") or "")
        if gid and q:
            n = group_scene.name_of(gid, q)
            if n:
                return n
    except Exception:
        pass
    # ② 档案里的昵称
    try:
        from . import profiles
        n = str((profiles.get_profile(q) or {}).get("nickname") or "").strip()
        if n:
            return n
    except Exception:
        pass
    return f"…{q[-4:]}" if len(q) > 4 else (q or "?")


def _clean_person_query(raw: str) -> str:
    """把模型常传的几种写法统一成「名字 / 完整 QQ / 尾号」。

    · @名字 / ＠名字
    · QQ4966 / QQ 4966
    · 白饭团子(4966) / 白饭团子（4966）
    · 白饭团子 4966
    """
    s = str(raw or "").strip().lstrip("@＠").strip()
    s = re.sub(r"^QQ\s*(?=\d)", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"[（(]\s*\d{3,12}\s*[)）]\s*$", "", s).strip()
    s = re.sub(r"\s+\d{3,12}$", "", s).strip()
    return s


async def _resolve_qq(raw: str) -> str:
    """「完整 QQ / 群名片 / 4 位尾号」→ 完整 QQ；认不出返回空串。

    2026-12-03：模型会把群聊标签里的「名字(4966)」当成 QQ 号传进来，
    于是 at(4966) 在群里显示成一串号码。这里统一走名册解析；
    解析不出来就**不抽**，别拿尾号当 QQ。

    2026-12-04：帮别人抽时模型经常传「白饭团子(4966)」或「@白饭团子」；
    先清洗再查，名册查不到再用 group_scene 缓存兜底。
    """
    raw = _clean_person_query(raw)
    if not raw:
        return ""
    m = re.fullmatch(r"(?:QQ)?\s*(\d{5,12})", raw, re.I)
    if m:
        return m.group(1)
    try:
        from . import llm, group_roster
        ev = llm.TOOL_CTX.get("event")
        bot = llm.TOOL_CTX.get("bot")
        gid = str(getattr(ev, "group_id", 0) or "")
        if gid and bot:
            members = await group_roster.members_of(bot, gid)
            hit = group_roster.find(members, raw, limit=1)
            if hit:
                return str(hit[0].get("user_id") or "")
        # bot/名册不可用时，用群聊现场缓存的「名字 -> QQ」兜底
        if gid:
            from . import group_scene
            nmap = group_scene.names_of(gid, {}) or {}
            ql = raw.lower()
            exact = [q for n, q in nmap.items() if str(n).strip().lower() == ql]
            if len(exact) == 1:
                return str(exact[0])
            sub = [q for n, q in nmap.items() if ql and ql in str(n).lower()]
            if len(sub) == 1:
                return str(sub[0])
    except Exception as e:
        logger.debug(f"[TAROT] 解析 {raw!r} 失败: {type(e).__name__}: {e}")
    return ""


def _luck_short(meaning: str, n: int = 30) -> str:
    """牌义压成 1~2 个短句（一行放得下）。"""
    parts = [x.strip() for x in re.split(r"[；;，,、]", str(meaning or ""))
             if x.strip()]
    s = "、".join(parts[:2])
    return s[:n] + ("…" if len(s) > n else "")


def today_summary(limit: int = 20, gid: str = "") -> dict:
    """今天谁抽了什么（按抽牌时间排序，不带图）。

    返回 {"date": "2026-12-02", "total": N, "rows": [
        {"qq","name","card","position","luck","ts"}, ...]}
    """
    today = _today()
    d = _load_limits()
    rows = []
    if d.get("date") == today:
        for qq, rec in (d.get("users") or {}).items():
            try:
                idx = int((rec or {}).get("card") or 0)
            except Exception:
                continue
            if not (0 <= idx < len(CARDS)):
                continue
            card = CARDS[idx]
            upright = bool((rec or {}).get("upright"))
            rows.append({
                "qq": str(qq),
                "name": _name_of(str(qq), gid=gid),
                # 只留中文名（「愚者(The Fool)」→「愚者」），一行放得下
                "card": re.sub(r"\s*\(.*?\)", "", card["name"]).strip(),
                "position": "正位" if upright else "逆位",
                "luck": _luck_short(card["upright"] if upright else card["reversed"]),
                "ts": int((rec or {}).get("ts") or 0),
            })
    rows.sort(key=lambda x: x["ts"])
    return {"date": today, "total": len(rows), "rows": rows[:max(1, int(limit))]}


def _image_of(index: int) -> Path:
    return IMG_DIR / f"{index}.png"


def _pending_meta() -> dict:
    """本轮「待发塔罗牌」的元信息：图片绝对路径 → 谁/什么牌。

    为什么需要：牌面图只是张画，群里连着几个人抽，图上没名字、她再忘记配字，
    根本分不清是谁的牌（用户 2026-12-03）。这里记一份，send 工具兜底用。
    """
    try:
        from . import llm
        m = llm.TOOL_CTX.get("tarot_pending")
        if not isinstance(m, dict):
            m = {}
            llm.TOOL_CTX["tarot_pending"] = m
        return m
    except Exception:
        return {}


async def _send_card_image(bot, ev, index: int, *, qq: str = "",
                           name: str = "", position: str = "",
                           card: str = "", luck: str = "") -> str:
    """把牌面图交给 bot.send（hold 工具会拦成待发编号）。

    2026-12-01：抽牌和「今天已经抽过」两条路径都要发图 —— 以前重复抽直接 return，
    她嘴上说「还是那张正位恶魔」，用户屏幕上什么都没有，看着就像没抽成。
    2026-12-03：图前先 @ 本人（群聊），并在待发元信息里记下牌名/正逆位/短牌义，
    这样「谁抽的」和「解说不解说」都不再依赖模型记得。
    """
    img = _image_of(index)
    if not (bot and ev):
        return "（没有会话信息，口述牌名和牌义就好）"
    if not img.exists():
        return "（没有这张牌的图，口述牌名和牌义就好）"
    try:
        from nonebot.adapters.onebot.v11 import (
            Message, MessageSegment, GroupMessageEvent)
        _q = "".join(ch for ch in str(qq or "") if ch.isdigit())
        msg = Message()
        # 群里先 @ 本人：QQ 会自己渲染群名片，不会出现「@100000009」。
        # 只认完整 QQ（≥5 位）：4 位尾号 at 出去就是一串号码。
        if len(_q) >= 5 and isinstance(ev, GroupMessageEvent):
            msg += MessageSegment.at(int(_q))
        msg += MessageSegment.image(f"file://{img.resolve()}")
        try:
            _pending_meta()[str(img.resolve())] = {
                "qq": _q, "name": str(name or ""),
                "position": str(position or ""), "card": str(card or ""),
                "luck": str(luck or ""),
            }
        except Exception:
            pass
        await bot.send(event=ev, message=msg)
        return ("（牌面图已进待发列表，图前已经自动 @ 了本人，文字里不用再写 @。"
                "**必须**用 send(pending=编号, text=你的解读) 把图和一句解说一起发出去；"
                "如果只发图，系统会替你补一句牌义，但最好还是你自己说。）")
    except Exception as e:
        logger.warning(f"[TAROT] 牌面图发送失败: {type(e).__name__}: {e}")
        return "（牌面图没发出去，口述牌名和牌义就好）"


async def _send_summary_card(data: dict) -> str:
    """今日总结卡片进待发列表（hold），返回给模型的提示。"""
    from . import llm
    bot = llm.TOOL_CTX.get("bot")
    ev = llm.TOOL_CTX.get("event")
    if not (bot and ev):
        return "\n（没有会话信息，口述就好）"
    try:
        from . import tarot_card
        img = await tarot_card.render_tarot_card(
            data["date"], data["total"], data["rows"])
        if not img:
            return "\n（卡片没渲染出来，口述就好）"
        from nonebot.adapters.onebot.v11 import MessageSegment
        await bot.send(event=ev,
                       message=MessageSegment.image(f"file://{Path(img).resolve()}"))
        return ("\n（今日塔罗卡片已进待发列表。用 send(pending=编号, text=一句话概括) "
                "把卡片发出去；别只发图，也别把整张表念一遍。）")
    except Exception as e:
        logger.warning(f"[TAROT] 总结卡片发送失败: {type(e).__name__}: {e}")
        return "\n（卡片没发出去，口述就好）"


async def today(args: dict) -> str:
    """LLM 工具：今天谁抽了什么（文字给模型，卡片进待发列表）。"""
    from . import llm
    ev = llm.TOOL_CTX.get("event")
    gid = str(getattr(ev, "group_id", "") or "")
    data = today_summary(limit=20, gid=gid)
    if not data["total"]:
        return "今天还没人抽塔罗牌。"
    lines = [f"今天共 {data['total']} 人抽了塔罗（{data['date']}）："]
    for i, r in enumerate(data["rows"], 1):
        lines.append(
            f"{i}. {r['name']}：{r['position']}「{r['card']}」｜{r['luck']}")
    if data["total"] > len(data["rows"]):
        lines.append(f"…还有 {data['total'] - len(data['rows'])} 人没列出")
    lines.append("按你自己的语气概括，别照抄整张表。")
    note = await _send_summary_card(data)
    return "\n".join(lines) + note


async def draw(args: dict) -> str:
    """抽一张塔罗牌；每人每天一张，重复抽返回当天同一张。"""
    from . import llm

    ev = llm.TOOL_CTX.get("event")
    raw = str((args or {}).get("qq") or "").strip()
    speaker = str(llm.TOOL_CTX.get("speaker_qq") or "")
    if not speaker and ev is not None:
        speaker = str(getattr(ev, "user_id", "") or "")
    speaker = "".join(ch for ch in speaker if ch.isdigit())
    if raw:
        qq = await _resolve_qq(raw)
        if not qq:
            return (f"没认出「{raw}」是谁。qq 要么填**完整 QQ 号**，要么填群里能对上的名字；"
                    "别填 4 位尾号（那只是群聊标签的缩写）。拿不准就问一句，别猜。")
    else:
        qq = speaker

    today = _today()
    limits = _load_limits()
    if limits.get("date") != today:
        limits = {"date": today, "users": {}}
    users = limits.setdefault("users", {})

    bot = llm.TOOL_CTX.get("bot")

    # 每人每天一张：抽过就返回当天同一张，不再随机
    # 2026-12-01：这条路径**也要发图**（见 _send_card_image 的注释）。
    who = _name_of(qq) if qq else "对方"

    if qq and users.get(qq):
        rec = users[qq] or {}
        idx = int(rec.get("card") or 0)
        upright = bool(rec.get("upright"))
        card = CARDS[idx]
        pos = "正位" if upright else "逆位"
        meaning = card["upright"] if upright else card["reversed"]
        note = await _send_card_image(
            bot, ev, idx, qq=qq, name=who, position=pos,
            card=re.sub(r"\s*\(.*?\)", "", card["name"]).strip(),
            luck=_luck_short(meaning))
        return (f"{who} 今天已经抽过了（每人每天 {PER_DAY} 张），结果没变：\n"
                f"{pos}「{card['name']}」\n{meaning}\n"
                "别再抽一次；把这张牌和牌义用自己的话说给这个人，别照抄。" + note)

    card = draw_card()
    if qq:
        users[qq] = {"card": card["index"], "upright": card["upright"],
                     "ts": int(time.time())}
        _save_limits({"date": today, "users": users})

    note = await _send_card_image(
        bot, ev, card["index"], qq=qq, name=who, position=card["position"],
        card=re.sub(r"\s*\(.*?\)", "", card["name"]).strip(),
        luck=_luck_short(card["meaning"]))

    return (f"抽到了（{who}）：{card['position']}「{card['name']}」\n"
            f"牌义：{card['meaning']}\n"
            f"每人每天限 {PER_DAY} 张，今天已经用掉。\n"
            f"用她自己的语气解读这张牌，说清这是给 {who} 抽的，别照抄牌义。" + note)
