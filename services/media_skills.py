# services/media_skills.py
"""媒体任务的后台 skill（图片 / 视频 / 卡片 / 转发 / 语音复读）。

账本在 `media_tasks`：这里只负责真正干活，干完 `finish()` → 唤醒一轮对话，
让她引用原消息正式回答（用户 2026-11-30 定的方案二）。

每个任务都保证有结局：
  · 成功 → 摘要进账本，唤醒回答；
  · 失败 → 也 finish，摘要写诚实的「没弄好 + 原因」，让她直说，
    绝不让「正在看」变成永远没有下文。
"""
import asyncio
import os
import time
import uuid
from pathlib import Path

from core import tuning
from services import media_tasks

TEMP = Path("data/temp_media")
TEMP.mkdir(parents=True, exist_ok=True)

# services 不 import plugins：插件在导入时把实现注册进来。
_PROVIDERS: dict = {}


def register_provider(name: str, fn) -> None:
    _PROVIDERS[str(name)] = fn


def _provider(name: str):
    return _PROVIDERS.get(str(name))


def _log(msg: str) -> None:
    try:
        from nonebot import logger
        logger.info(msg)
    except Exception:
        pass


async def _download(url: str, timeout: float = 30) -> bytes:
    if not url:
        return b""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=timeout,
                                     follow_redirects=True) as c:
            r = await c.get(url)
            if r.status_code == 200:
                return r.content
            _log(f"[MEDIA] 下载失败 HTTP {r.status_code}：{url[:80]}")
    except Exception as e:
        _log(f"[MEDIA] 下载异常 {type(e).__name__}: {e}")
    return b""


def _seg_text(msg) -> str:
    """OneBot message 数组 → 纯文本（转发/卡片节点用）。"""
    if isinstance(msg, str):
        return msg.strip()
    out = []
    for s in msg or []:
        if not isinstance(s, dict):
            continue
        t = str(s.get("type") or "")
        d = s.get("data") or {}
        if t == "text":
            out.append(str(d.get("text") or ""))
        elif t == "image":
            out.append("[图片]")
        elif t == "face":
            out.append("[表情]")
        elif t == "record":
            out.append("[语音]")
        elif t == "at":
            out.append("@" + str(d.get("qq") or ""))
    return "".join(out).strip()


async def _image_detail(info: dict, bot) -> str:
    url = str(info.get("url") or "")
    fid = str(info.get("file_id") or info.get("file") or "")
    # 引用消息的 CDN 链接可能过期：先问 NapCat 要一份新的（和识图同一条路）
    if fid and bot is not None:
        try:
            res = await bot.call_api("get_image", file=fid) or {}
            url = str(res.get("url") or url)
            _local = str(res.get("file") or "")
            for _p in (_local, f"/app/napcat/cache/{Path(_local).name}"
                       if _local else ""):
                if _p and os.path.exists(_p):
                    data = Path(_p).read_bytes()
                    if data:
                        return await _image_from_bytes(data, url)
        except Exception:
            pass
    data = await _download(url, timeout=30)
    if not data:
        return "（图片下载失败，链接可能已经过期）"
    return await _image_from_bytes(data, url)


async def _image_from_bytes(data: bytes, url: str = "") -> str:
    fn = _provider("vision")
    if not fn:
        return "（图片识别没加载）"
    rec = await fn(data, url=url) or {}
    desc = str(rec.get("desc") or "").strip()
    report = str(rec.get("report") or "").strip()
    if not desc and not report:
        return "（图片没识别出内容）"
    detail = desc or report
    if report and report not in detail:
        detail = f"{detail}\n{report}"[:1200]
    return detail


async def _video_detail(info: dict) -> str:
    from services import video_understand as vu
    url = str(info.get("url") or "")
    data = await _download(url, timeout=180)
    if not data:
        return "（视频下载失败，链接可能已经过期）"
    d = TEMP / f"v_{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "in.mp4"
    try:
        p.write_bytes(data)
        frames = await vu.sample_frames(p, d / "frames")
        fd = await vu.understand_frames(frames, title="") if frames else ""
        out = await vu.summarize("群友发的视频", "", fd) if fd else ""
        detail = (out or fd or "").strip()
        return detail or "（视频抽了帧但没看出内容）"
    finally:
        try:
            await vu.cleanup_dir(d)
        except Exception:
            pass


async def _card_detail(info: dict) -> str:
    url = str(info.get("url") or "")
    title = str(info.get("title") or "").strip()
    if not url.startswith("http"):
        return f"（卡片没有链接，只有文字：{title or info.get('text') or '空'}）"
    # B 站视频卡片：走视频那条线（标题/简介/字幕），别只当普通网页读
    if "bilibili.com" in url or "b23.tv" in url:
        return await _bili_card_detail(url, title)
    from services import web_page
    try:
        page = await web_page.fetch_page(url) or {}
    except Exception as e:
        return f"（链接打不开：{type(e).__name__}）"
    t = str(page.get("title") or title or "").strip()
    body = str(page.get("text") or "").strip()
    if not t and not body:
        return "（链接打开了，但没抓到正文）"
    return (f"《{t}》\n{body[:900]}" if t else body[:900]).strip()


async def _bili_card_detail(url: str, title: str = "") -> str:
    from services import link_preview as lp
    from services import video_understand as vu
    try:
        detail = await lp.bili_detail(url) or {}
    except Exception as e:
        return f"（B站视频信息拉取失败：{type(e).__name__}）"
    t = str(detail.get("title") or title or "").strip()
    desc = str(detail.get("desc") or "").strip()
    bvid = str(detail.get("bvid") or "") or vu.extract_bvid(url)
    subtitle = ""
    cid = int(detail.get("cid") or 0)
    if bvid and cid:
        try:
            subtitle = await lp.bili_subtitle(bvid, cid, max_chars=3000)
        except Exception:
            subtitle = ""
    out = await vu.summarize(t, desc, "", subtitle) if (desc or subtitle) else ""
    if out:
        return out
    parts = [x for x in (f"《{t}》" if t else "", desc[:800], subtitle[:800]) if x]
    return "\n".join(parts) or "（B站视频拿到了，但没抓到简介/字幕）"


async def _forward_detail(info: dict, bot) -> str:
    fid = str(info.get("forward_id") or info.get("file") or "")
    if not fid or bot is None:
        return "（转发内容拿不到）"
    try:
        res = await bot.get_forward_msg(id=fid) or {}
    except Exception as e:
        return f"（转发内容拉取失败：{type(e).__name__}）"
    nodes = res.get("messages") or res.get("message") or []
    lines = []
    for n in nodes[:40]:
        if not isinstance(n, dict):
            continue
        sender = ((n.get("sender") or {}).get("nickname")
                  or (n.get("sender") or {}).get("card") or "某人")
        txt = _seg_text(n.get("message") or n.get("content"))
        if txt:
            lines.append(f"{sender}：{txt}")
    return "\n".join(lines)[:1200] or "（转发里没有文字内容）"


async def _voice_repeat(info: dict, bot, task: dict) -> tuple:
    """引用一条语音 + 「复读一遍」：NapCat 取 mp3 → RVC 她的声音 → 引用原消息发出去。

    返回 (摘要, 是否已把音频发出去)。已发出时唤醒轮只补一句口头话，
    不再重复引用同一条（见 media_tasks.wake_text）。
    """
    from services import skill_switch
    if not skill_switch.is_enabled("rvc"):
        return "（语音复读能力被主人关掉了）", False
    fid = str(info.get("file") or "")
    if not fid or bot is None:
        return "（语音文件拿不到）", False
    src = TEMP / f"rec_{uuid.uuid4().hex[:8]}.mp3"
    local = ""
    try:
        res = await bot.call_api("get_record", file=fid, out_format="mp3") or {}
        local = str(res.get("file") or res.get("path") or "")
    except Exception as e:
        _log(f"[MEDIA] get_record 失败: {type(e).__name__}: {e}")
    try:
        if local and os.path.exists(local):
            Path(src).write_bytes(Path(local).read_bytes())
        else:
            url = str(info.get("url") or "")
            data = await _download(url, timeout=60)
            if data:
                Path(src).write_bytes(data)
        if not src.exists() or src.stat().st_size < 1024:
            return "（这条语音我没取下来）", False
        rvc = _provider("rvc")
        if not rvc:
            return "（复读没加载：RVC 不可用）", False
        out, err = await rvc(
            str(src),
            wait_sec=tuning.f("MEDIA_REPEAT_WAIT_SEC"))
        if not out:
            return f"（复读没成功：{err or '变声失败'}）", False
        # 太长的语音不整段发（怕 QQ 拒收 / 刷屏），截前一段
        final = out
        trim_for_voice = _provider("trim")
        try:
            max_mb = tuning.f("COVER_VOICE_MAX_MB") or 1.0
            max_sec = tuning.f("COVER_VOICE_MAX_SEC")
            if trim_for_voice and Path(out).stat().st_size / 1048576 > max_mb:
                cut = TEMP / f"rec_cut_{uuid.uuid4().hex[:6]}.mp3"
                if await asyncio.to_thread(trim_for_voice, str(out),
                                           max_mb, str(cut), max_sec):
                    final = cut
        except Exception:
            pass
        from nonebot.adapters.onebot.v11 import MessageSegment
        ev = task.get("event")
        mid = str(task.get("mid") or "")
        segs = []
        if mid.isdigit():
            segs.append(MessageSegment.reply(int(mid)))
        segs.append(MessageSegment.record(
            file=f"file://{os.path.abspath(str(final))}"))
        await bot.send(ev, segs)
        _log(f"[MEDIA] 语音复读已发送 #{mid}（{Path(final).name}）")
        return "已经用她的声音把那条语音复读出来，并引用原消息发出去了。", True
    finally:
        for f in (src,):
            try:
                Path(f).unlink(missing_ok=True)
            except Exception:
                pass


async def run_task(task: dict, info: dict, bot) -> None:
    """后台执行一条媒体任务；无论成败都会 finish（失败也让她有话说）。"""
    kind = str(task.get("kind") or "")
    tid = str(task.get("id") or "")
    detail = ""
    try:
        media_tasks.start(tid)
        if kind in ("image", "gif"):
            detail = await _image_detail(info, bot)
        elif kind == "video":
            detail = await _video_detail(info)
        elif kind == "card":
            detail = await _card_detail(info)
        elif kind == "forward":
            detail = await _forward_detail(info, bot)
        elif kind == "repeat":
            detail, _sent = await _voice_repeat(info, bot, task)
            if _sent:
                media_tasks.mark_sent(tid)
        else:
            detail = "（这种情况我还不擅长处理）"
    except Exception as e:
        detail = f"（处理时出错了：{type(e).__name__}）"
        _log(f"[MEDIA] 任务 {tid}（{kind}）异常: {type(e).__name__}: {e}")
    if not detail:
        detail = "（这条没处理出有用的内容）"
    try:
        media_tasks.finish(tid, detail, ok=True)
        from services import segments
        ev = task.get("event")
        mid = str(task.get("mid") or "")
        sk = str(task.get("session_key") or "")
        if mid and sk:
            segments.set_media(sk, mid, kind=kind, state="done",
                               brief=str(detail).splitlines()[0][:60])
    except Exception as e:
        _log(f"[MEDIA] finish 失败 {tid}: {type(e).__name__}: {e}")
