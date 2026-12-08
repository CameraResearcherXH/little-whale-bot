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
import subprocess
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


_BAD_NAME = r'[\\/:*?"<>|\r\n\t]+'


def _safe_name(title: str, fallback: str = "cover") -> str:
    """把歌名洗成能当文件名的样子（用户 2026-12-05：别再叫 out/cut）。"""
    import re as _re
    t = _re.sub(_BAD_NAME, " ", str(title or "")).strip()
    t = _re.sub(r"\s+", " ", t)[:40].strip()
    return t or fallback


def _rename_cover(src, title: str, *, suffix: str = "") -> Path:
    """复制一份到「歌名_cover[后缀].mp3」，发出去的文件名就是它。"""
    p = Path(src)
    name = f"{_safe_name(title)}_cover{suffix}{p.suffix or '.mp3'}"
    out = p.parent / name
    try:
        if out.resolve() == p.resolve():
            return p
        out.write_bytes(p.read_bytes())
        return out
    except Exception:
        return p


def _duration_sec(path) -> float:
    """ffprobe 读时长；失败返回 0。"""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=10)
        return float((r.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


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


async def _card_audio_repeat(info: dict, bot, task: dict) -> tuple:
    """引用 B 站卡片 + 「复读音频」：下载视频 → ffmpeg 抽 mp3 → 可选 RVC → 发语音。

    以前卡片只走 `_card_detail`（标题/简介/字幕总结），所以只会「讲内容」，
    不会「复读音频」。这里补卡片音频路径。
    """
    url = str(info.get("url") or "")
    if not ("bilibili.com" in url or "b23.tv" in url):
        return "（这张卡片不是 B 站视频，音频我扒不下来）", False
    from services import link_preview as lp, video_understand as vu
    try:
        detail = await lp.bili_detail(url) or {}
    except Exception as e:
        return f"（B站信息拉取失败：{type(e).__name__}）", False
    bvid = str(detail.get("bvid") or vu.extract_bvid(url) or "")
    cid = int(detail.get("cid") or 0)
    if not bvid or not cid:
        return "（B站视频信息没拿到，音频扒不下来）", False
    duration = int(detail.get("duration") or 0)
    if duration > 600:
        return f"（视频 {duration} 秒太长，先不扒整段音频）", False

    d = TEMP / f"ca_{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        mp4 = await vu.download_video(
            bvid, cid, d, buvid=str(detail.get("buvid") or ""))
        if not mp4:
            return "（视频下载失败，音频没扒到）", False
        mp3 = d / "audio.mp3"
        r = await asyncio.to_thread(
            subprocess.run,
            ["ffmpeg", "-y", "-i", str(mp4), "-vn",
             "-acodec", "libmp3lame", "-b:a", "64k", str(mp3)],
            capture_output=True, timeout=120)
        if r.returncode != 0 or not mp3.exists() or mp3.stat().st_size < 1024:
            err = (r.stderr or b"")[-200:].decode("utf-8", "ignore")
            return f"（音频抽取失败：{err or '空文件'}）", False

        # 2026-12-03 用户：复读 = 下载后走 RVC 翻唱，**不发原音频**。
        from services import skill_switch
        if not skill_switch.is_enabled("rvc"):
            return "（复读需要 RVC，当前没开）", False
        rvc = _provider("rvc")
        if not rvc:
            return "（复读需要 RVC，但没加载）", False
        try:
            # 2026-12-05：卡片音频是**带 BGM 的歌**，with_inst=True 走 rvc_mix
            # （Demucs 分离 → RVC → 连伴奏一起混回来）。
            # 以前固定 with_inst=False，用户听到的就是「只有人声、BGM 没了」。
            out, err, _full = await rvc(
                str(mp3), wait_sec=tuning.f("MEDIA_REPEAT_WAIT_SEC"),
                with_inst=True,
                deliver={"gid": str(task.get("gid") or ""),
                         "uid": str(task.get("qq") or ""),
                         "label": str(task.get("brief") or "")[:40]})
        except Exception as e:
            return f"（RVC 复读异常：{type(e).__name__}: {e}）", False
        if not out:
            return f"（RVC 复读失败：{err or '没返回成品'}）", False
        final = out

        # 太长/太大就截前一段；用户定：超过 1 分半只发一部分
        too_long = False
        dur = await asyncio.to_thread(_duration_sec, final)
        _trimmed = False
        try:
            trim = _provider("trim")
            max_mb = tuning.f("COVER_VOICE_MAX_MB") or 1.0
            # 2026-12-05：**不要再 min(90)**。算力机已经按 tuning 的值截过一次，
            # 这里再截一刀就是「100 → 90」，白掉 10 秒、还切在半句上。
            # 服务器只在算力机没截（老版本 node.py）或文件超大时兜底。
            max_sec = tuning.f("COVER_VOICE_MAX_SEC") or 90.0
            too_long = dur > max_sec + 0.5
            need_trim = too_long or Path(final).stat().st_size / 1048576 > max_mb
            if trim and need_trim:
                cut = d / "cut.mp3"
                # trim_for_voice 返回 (ok, seconds)；tuple 永远 truthy，
                # 以前会把没生成的 cut 当成成品 → 「成品不见了」。
                _ok, _ = await asyncio.to_thread(
                    trim, str(final), max_mb, str(cut), max_sec)
                if _ok:
                    final = cut
                    _trimmed = True
        except Exception:
            pass
        # trim provider 没注册/失败时，至少本地 ffmpeg 截到 90 秒；
        # 绝不能把 3 分钟的整段当「一部分」发出去。
        if too_long and not _trimmed:
            cut = d / "cut.mp3"
            rr = await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-y", "-i", str(final), "-t", f"{max_sec:.0f}",
                 "-acodec", "libmp3lame", "-b:a", "64k", str(cut)],
                capture_output=True, timeout=120)
            if rr.returncode == 0 and cut.exists() and cut.stat().st_size > 1024:
                final = cut
            else:
                return "（音频超过 1 分半，截断失败，先不发了）", False

        final = Path(final)
        # RVC 回传的是 wav；NapCat 对 wav 语音偶尔报
        # 「Failed to open input」→ 统一转成 mp3 再发。
        if final.suffix.lower() == ".wav":
            mp3_final = d / "final.mp3"
            rr = await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-y", "-i", str(final), "-vn",
                 "-acodec", "libmp3lame", "-b:a", "64k", str(mp3_final)],
                capture_output=True, timeout=120)
            if rr.returncode == 0 and mp3_final.exists():
                final = mp3_final
        if not final.exists():
            return f"（RVC 成品不见了：{final}）", False
        # 2026-12-05：文件名用「歌名_cover」，别再是 out_xxx / cut
        _title = str(detail.get("title") or "").strip()
        if _title:
            final = _rename_cover(final, _title)
            if _full:
                _full = _rename_cover(_full, _title, suffix="_full")
        # 「整首」到底多长，打出来别靠猜（用户 2026-12-05 反馈整首只有 90 秒）
        try:
            _v_dur = await asyncio.to_thread(_duration_sec, final)
            _f_dur = await asyncio.to_thread(_duration_sec, _full) if _full else 0.0
            _log(f"[MEDIA] 成品时长：语音版 {_v_dur:.1f}s"
                 f"｜完整版 {_f_dur:.1f}s（{_full}）")
            if _full and _f_dur <= _v_dur + 1.0:
                _log("[MEDIA] 完整版不比语音版长 → 不登记整首")
                _full = None
        except Exception:
            pass
        _log(f"[MEDIA] 卡片音频发送前：{final}（{final.stat().st_size} bytes）")

        from nonebot.adapters.onebot.v11 import MessageSegment
        ev = task.get("event")
        mid = str(task.get("mid") or "")
        # 2026-12-05：算力机把「语音版 + 完整版」一起回传（output2），
        # 这里登记「要整首」，用户回「要 / 整首」就把完整版发成文件。
        _offer = False
        try:
            if _full and Path(_full).exists() and Path(_full).stat().st_size > 1024:
                from plugins.song_cover import offer_full as _offer_full
                _offer = _offer_full(
                    ev, _full, title=str(task.get("title") or ""))
        except Exception as e:
            _log(f"[MEDIA] 登记整首失败: {type(e).__name__}: {e}")
        segs = []
        if mid.isdigit():
            segs.append(MessageSegment.reply(int(mid)))
        segs.append(MessageSegment.record(
            file=f"file://{os.path.abspath(str(final))}"))
        if too_long or _offer:
            if too_long:
                _mins = int(dur // 60)
                _secs = int(round(dur % 60))
                _len = f"{_mins} 分 {_secs} 秒" if _mins else f"{_secs} 秒"
                segs.append(MessageSegment.text(
                    f"这段有 {_len}，太长了，我先发一部分；要完整版再跟我说「要」。"))
            else:
                segs.append(MessageSegment.text(
                    "整首挺长的，先发这一段；要完整的再跟我说「要」。"))
        try:
            await asyncio.wait_for(bot.send(ev, segs), timeout=30)
            _log(f"[MEDIA] 卡片音频已发送 #{mid}（{Path(final).name}）")
            return "已经把这段音频用她的声音做出来，并引用原消息发出去了。", True
        except asyncio.TimeoutError:
            # NapCat 传语音偶尔会卡住；不能一直挂着不 wake。
            _log(f"[MEDIA] 卡片音频语音发送超时 #{mid}，改发文件")
            try:
                await bot.send(ev, "语音上传超时了，先把音频文件发你")
                gid = int(getattr(ev, "group_id", 0) or 0)
                if gid:
                    await asyncio.wait_for(
                        bot.call_api(
                            "upload_group_file", group_id=gid,
                            file=os.path.abspath(str(final)),
                            name=Path(final).name),
                        timeout=30)
                return "语音上传超时，已改发音频文件。", True
            except Exception as e2:
                return f"（音频发送失败：{type(e2).__name__}: {e2}）", False
        except Exception as e:
            return f"（音频发送失败：{type(e).__name__}: {e}）", False
    except Exception as e:
        return f"（卡片音频处理失败：{type(e).__name__}: {e}）", False
    finally:
        try:
            await vu.cleanup_dir(d)
        except Exception:
            pass


async def _forward_detail(info: dict, bot) -> str:
    fid = str(info.get("forward_id") or info.get("file")
              or info.get("id") or "")
    if not fid or bot is None:
        # 兜底：消息本身带预览文本（「转发的聊天记录，共 N 条…」）就先给她这些，
        # 总比一句「拿不到」强 —— 真机 2026-12-06 她连着两次回「拆开是空的」。
        _prev = str(info.get("text") or "").strip()
        if _prev and "转发" in _prev:
            return f"（只拿到预览，没展开全文）{_prev[:800]}"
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
        # 语音复读 = 纯人声（with_inst=False）：不要凭空长出伴奏
        out, err, _full = await rvc(
            str(src),
            wait_sec=tuning.f("MEDIA_REPEAT_WAIT_SEC"),
            deliver={"gid": str(task.get("gid") or ""),
                     "uid": str(task.get("qq") or ""),
                     "label": str(task.get("brief") or "")[:40]})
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
        # 2026-12-05：语音太长时算力机会同时回「截断版 + 完整版」，
        # 登记一下，用户回「要 / 整首」就把完整版发成文件。
        _offer = False
        try:
            if _full and Path(_full).exists() and Path(_full).stat().st_size > 1024:
                from plugins.song_cover import offer_full as _offer_full
                _offer = _offer_full(ev, _full)
        except Exception as e:
            _log(f"[MEDIA] 登记整首失败: {type(e).__name__}: {e}")
        segs = []
        if mid.isdigit():
            segs.append(MessageSegment.reply(int(mid)))
        segs.append(MessageSegment.record(
            file=f"file://{os.path.abspath(str(final))}"))
        if _offer:
            segs.append(MessageSegment.text("有点长，先发一段；要完整的跟我说「要」。"))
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
        elif kind == "card_audio":
            detail, _sent = await _card_audio_repeat(info, bot, task)
            if _sent:
                media_tasks.mark_sent(tid)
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
