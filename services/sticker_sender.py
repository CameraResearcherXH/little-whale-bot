# services/sticker_sender.py
import os
import base64
from pathlib import Path

from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment
from services.sticker_library import sticker_lib
from services.sticker_receiver import bump_sent

# 2026-12-04 用户：「function 注册的发送带图片的工具可能都不太能发送」。
# 真机日志：`ActionFailed(retcode=1200, Timeout: NTEvent ... sendMsg)`。
# 根因有两条，都在这里治：
#   ① base64 发图：8MB 的 GIF 会变成 11MB 的 JSON 走 WS，光序列化就要几秒；
#   ② NapCat 的 sendMsg 超时 = baseTimeout + 体积/uploadSpeedKBps（默认 10s + 256KB/s），
#      8MB → 42s，而 bot 侧 API_TIMEOUT 只有 30s，必超时。
# 所以：优先 file://（两个容器共享 ./data，绝对路径一致），超过阈值先瘦身。
# 2026-12-04 二次真机：群图上传实测只有 ~30KB/s，850KB 要 30s 才到；
# 阈值压到 600KB（库里中位数 417KB，只有十几张大图会走瘦身）。
MAX_SEND_BYTES = 600_000
SHRINK_DIR = Path("data/temp/sticker_out")


def _is_send_timeout(exc: BaseException) -> bool:
    """是不是「NapCat 回执超时」而不是真的没发出去。

    ⚠️ 2026-12-04 真机：`retcode=1200 Timeout ... sendMsg` 之后 1 秒，
    NapCat 日志里就出现了「发送 -> 群聊 [图片]」—— 图是到了的，只是回执慢。
    这种必须当成功，否则会退回 base64 再发一遍 → 群里两张一样的图。
    """
    info = getattr(exc, "info", None)
    if isinstance(info, dict) and info.get("retcode") == 1200:
        return True
    msg = str(exc).lower()
    return "timeout" in msg or "retcode=1200" in msg or "send_msg" in msg

# 单图桶 → 近义大桶。
# 2026-12-02 用户：「她最近老是发疑惑表情包，但场景并不是疑惑」。
# 「疑惑」这个标签库里只有 1 张（托腮+问号那张），她每次写 <sticker:疑惑> 都是同一张；
# 换成「思考」（28 张）既贴切又不会每次都长一样。同类的还有「嫌弃」「无辜可爱」。
TAG_ALIAS = {
    "疑惑": "思考",
    "嫌弃": "无语",
    "无辜可爱": "撒娇",
}
SINGLETON_MIN = 2        # 桶里可用图少于这个数，就考虑换近义大桶

REPLY_FALLBACK_TAG = {
    "开心": "嘲笑", "嘲笑": "开心", "无语": "困",
    "委屈": "哭", "生气": "嘲笑", "困": "无语",
    "撒娇": "开心", "难过": "哭", "思考": "无语",
    "搞怪": "嘲笑", "打招呼": "开心", "吃瓜": "无语",
    "惊讶": "嘲笑", "害羞": "撒娇", "点赞": "开心",
    "狗头": "嘲笑",
}


def _b64_uri(path: str) -> str:
    """兜底用：读本地图片转 base64 URI（NapCat 读不到文件时才走这条）。"""
    try:
        with open(path, "rb") as f:
            return f"base64://{base64.b64encode(f.read()).decode()}"
    except Exception as e:
        logger.warning(f"[STICKER] 读图失败 {path}: {e}")
        return ""


def _file_uri(path: str) -> str:
    """本地文件 → NapCat 能直接读的 file:// 绝对路径。

    bot 与 napcat 两个容器都把宿主 ./data 挂到 /app/data，绝对路径两边一致。
    走 file:// 的好处：不用把整张图塞进 WS 的 JSON（8MB GIF → 11MB JSON）。
    """
    try:
        p = Path(str(path or ""))
        if not p.is_file():
            return ""
        return "file://" + str(p.resolve())
    except Exception:
        return ""


def _shrink(path: str) -> str:
    """发送前瘦身：大图/大 GIF 压一份到 data/temp/sticker_out/。

    NapCat 按 256KB/s 估 sendMsg 超时，8MB 的动图 = 42s，一定超时。
    压不动就退回原图 —— 宁可贵一点，也别因为压不了就发不出去。
    """
    try:
        p = Path(str(path or ""))
        if not p.is_file() or p.stat().st_size <= MAX_SEND_BYTES:
            return str(path)
    except Exception:
        return str(path)
    try:
        from PIL import Image, ImageSequence

        SHRINK_DIR.mkdir(parents=True, exist_ok=True)
        out = SHRINK_DIR / f"{p.stem}_{int(p.stat().st_mtime)}"
        im = Image.open(p)
        n = int(getattr(im, "n_frames", 1) or 1)
        if n <= 1:
            im = im.convert("RGB")
            w, h = im.size
            scale = min(1.0, 900.0 / max(w, h))
            if scale < 1.0:
                im = im.resize((max(2, int(w * scale)), max(2, int(h * scale))),
                               Image.Resampling.LANCZOS)
            out = out.with_suffix(".jpg")
            im.save(out, "JPEG", quality=82, optimize=True)
        else:
            frames, durs = [], []
            step = max(1, n // 36)
            for i, fr in enumerate(ImageSequence.Iterator(im)):
                if i % step:
                    continue
                f = fr.convert("RGBA")
                w, h = f.size
                scale = min(1.0, 200.0 / max(w, h))
                if scale < 1.0:
                    f = f.resize((max(2, int(w * scale)), max(2, int(h * scale))),
                                 Image.Resampling.LANCZOS)
                frames.append(f)
                durs.append(int(fr.info.get("duration") or 60))
            if not frames:
                return str(path)
            out = out.with_suffix(".gif")
            frames[0].save(out, "GIF", save_all=True, append_images=frames[1:],
                           duration=durs, loop=0, optimize=True, disposal=2)
        if out.is_file() and out.stat().st_size < p.stat().st_size:
            logger.info(f"[STICKER] 瘦身 {p.stat().st_size // 1024}KB → "
                        f"{out.stat().st_size // 1024}KB（{p.name}）")
            return str(out)
    except Exception as e:
        logger.warning(f"[STICKER] 压缩失败（用原图）: {type(e).__name__}: {e}")
    return str(path)


def _pick(tag: str) -> tuple:
    """
    挑一张：精确标签 → 自由词归一化 → 近义标签 → 库内标签互含。
    返回 (pick, tried)。

    指定了 tag 但全落空时**不随机兜底**（用户 2026-11-18：库里没这个标签就明说，别乱发别的）；
    只有 tag 为空（纯随机发）时才 pick_any。
    """
    pick = None
    tried = []
    if tag:
        # ① 单图桶先换近义大桶（疑惑→思考），避免「每次都同一张」
        _alt = TAG_ALIAS.get(tag)
        if (_alt and sticker_lib.tag_count(tag) < SINGLETON_MIN
                and sticker_lib.tag_count(_alt) >= SINGLETON_MIN):
            pick = sticker_lib.pick_by_tag(_alt)
            if pick:
                tried.append(f"{tag}→{_alt}（单图桶换大桶）")
        # ② 精确标签
        if not pick:
            pick = sticker_lib.pick_by_tag(tag)
            if pick:
                tried.append(tag)
        if not pick:
            # 自由心情词（得意洋洋/最强）→ 先归一化到标准标签（得意）
            std = ""
            try:
                from services.sticker_receiver import coerce_tag
                std = coerce_tag(tag) or ""
            except Exception:
                std = ""
            if std and std != tag:
                pick = sticker_lib.pick_by_tag(std)
                if pick:
                    tried.append(f"{tag}→{std}")
            # 近义表（REPLY_FALLBACK_TAG 用标准标签做 key）
            if not pick:
                alt = REPLY_FALLBACK_TAG.get(std or tag)
                if alt:
                    pick = sticker_lib.pick_by_tag(alt)
                    if pick:
                        tried.append(f"{tag}→{alt}")
            # 库内标签和自由词互相包含（得意洋洋 ↔ 得意）
            if not pick:
                pick = sticker_lib.pick_by_fuzzy(tag)
                if pick:
                    tried.append(f"{tag}→{pick.get('tag')}")
            # ④ 语义兜底（2026-12-08）：上面全是「字面/硬编码关键词」，
            #    「心里发酸」「被戳到」「麻了」这类说法一个都命中不了 → 静默不发。
            #    交给 sticker_semantic：短语表 → 心情档位 → 2-gram 相似。
            if not pick:
                try:
                    from services import sticker_semantic as _sem
                    _t, _s = _sem.best(tag)
                    if _t and _t != tag:
                        pick = sticker_lib.pick_by_tag(_t)
                        if pick:
                            tried.append(f"{tag}→{_t}（语义 {_s:.2f}）")
                except Exception as e:
                    logger.debug(f"[STICKER] 语义匹配失败: {type(e).__name__}: {e}")
        return pick, tried

    # tag 为空 → 随便一张能发的（不是随便一条 index，否则会挑到坏数据）
    pick = sticker_lib.pick_any()
    if pick:
        tried.append("随机兜底")
    return pick, tried


async def _deliver(bot: Bot, event: MessageEvent, pick: dict) -> bool:
    """把挑好的那一张真正发出去。mface 优先，其次 file://，最后 base64。"""
    if pick.get("mface_id"):
        try:
            await bot.send(event, MessageSegment.mface(pick["mface_id"]))
            bump_sent()
            return True
        except Exception as e:
            logger.warning(f"[STICKER] 发 mface 失败（id={pick['mface_id']}），改发图片: {e}")

    path = pick.get("path")
    if not path or not os.path.exists(path):
        logger.warning(f"[STICKER] 挑到的表情文件不存在: {path!r}，本条跳过")
        return False

    send_path = _shrink(path)
    uri = _file_uri(send_path)
    if uri:
        try:
            await bot.send(event, MessageSegment.image(uri))
            bump_sent()
            return True
        except Exception as e:
            if _is_send_timeout(e):
                # 图其实已经到了（真机验证），**不能**再发一遍
                logger.info(f"[STICKER] file:// 回执超时（图稍后到），按成功处理: "
                            f"{type(e).__name__}")
                bump_sent()
                return True
            # 其他错误（NapCat 读不到文件等）→ 退回 base64 再试一次
            logger.warning(f"[STICKER] file:// 发送失败，改 base64: {type(e).__name__}: {e}")

    b64 = _b64_uri(send_path)
    if not b64:
        return False
    try:
        await bot.send(event, MessageSegment.image(b64))
        bump_sent()
        return True
    except Exception as e:
        if _is_send_timeout(e):
            logger.info(f"[STICKER] base64 回执超时（图稍后到），按成功处理: "
                        f"{type(e).__name__}")
            bump_sent()
            return True
        logger.warning(f"[STICKER] 发图失败: {type(e).__name__}: {e}")
        return False


async def send_sticker_by_tag(bot: Bot, event: MessageEvent, tag: str) -> bool:
    """
    按标签发一张表情：精确标签 → 近义标签 → 随便一张能发的。
    每一步都只从「真的能发出去」的条目里挑（pick_by_tag / pick_any 内部已过滤）。
    """
    if not sticker_lib.index:
        logger.debug("[STICKER] 表情库空，跳过")
        return False

    # 2026-12-08：库内没有这个标签时，先用**向量**找语义最近的（异步、带缓存）；
    # 拿不到向量就原样交给 _pick（它会走短语表 + 2-gram）。
    if tag and tag not in sticker_lib.tag_counts():
        try:
            from services import sticker_semantic as _sem
            _t, _s = await _sem.best_async(tag)
            if _t and _t != tag:
                logger.debug(f"[STICKER] 语义路由 {tag!r} → {_t!r}（{_s:.2f}）")
                tag = _t
        except Exception as e:
            logger.debug(f"[STICKER] 语义路由失败: {type(e).__name__}: {e}")

    pick, tried = _pick(tag)
    if not pick:
        if tag:
            # 用户 2026-11-24：「有这个表情她却说没有，干脆别发提示词；
            # 宁愿不发也不要发个提示词。」→ 只在日志留痕，不再往群里补一句。
            logger.info(f"[STICKER] 没有「{tag}」这个标签的表情（{tried}），静默跳过")
        else:
            h = sticker_lib.health()
            logger.warning(
                f"[STICKER] 没有可发的表情（库存 {h['total']} 条，"
                f"可用 {h['usable']} 条，坏文件 {h['broken_file']} 条）"
                f"—— 发 /清理表情 清掉坏数据"
            )
        return False

    logger.info(f"[STICKER] 发表情 tag={tag!r} → {pick.get('tag')!r}（{tried}）")
    return await _deliver(bot, event, pick)


async def send_sticker_test(bot: Bot, event: MessageEvent, tag: str = "") -> dict:
    """
    给 /发表情 测试命令用：发一张并回报细节（挑了哪张、走哪条路、失败原因）。
    返回 {ok, tag, file, path, mface, tried, error}
    """
    info = {"ok": False, "tag": tag, "file": "", "path": "", "mface": "",
            "tried": [], "error": ""}
    if not sticker_lib.index:
        info["error"] = "表情库是空的，先发 /导入表情"
        return info

    pick, tried = _pick(tag)
    info["tried"] = tried
    if not pick:
        if tag:
            info["error"] = f"没有「{tag}」这个标签的表情"
        else:
            h = sticker_lib.health()
            info["error"] = (
                f"挑不到能发的（库存 {h['total']}，可用 {h['usable']}，"
                f"坏文件 {h['broken_file']}）"
            )
        return info

    info["tag"] = str(pick.get("tag") or "")
    info["path"] = str(pick.get("path") or "")
    info["file"] = os.path.basename(info["path"]) if info["path"] else ""
    info["mface"] = str(pick.get("mface_id") or "")
    logger.info(f"[STICKER] 测试发表情 tag={tag!r} → {pick.get('tag')!r}（{tried}）")
    info["ok"] = await _deliver(bot, event, pick)
    if not info["ok"]:
        info["error"] = "发送接口报错（见 docker logs 的 [STICKER] 行）"
    return info

