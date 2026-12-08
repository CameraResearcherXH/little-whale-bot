"""open_link —— 先把一条链接看清楚是什么，再决定用哪个工具。

2026-12-07 用户：「有些链接总会默认走网易云或者 bilibili 的 url。理论上她应该自己
去自由访问、根据用户需求看哪些工具更方便。」

以前是按平台硬编码：b23 → 看视频，网易云 → 翻唱，其它 → 抓网页。
链接千奇百怪（QQ音乐 / 酷狗 / 汽水 / YouTube / 直链 mp3 / 抖音…），
没覆盖到的就只能回「打不开」。

这里给她一个**通用入口**：给一条链接，返回「什么平台 / 什么类型 / 标题 / 讲了什么 /
建议用哪个工具」。她自己看完再决定，不再被硬编码绑住。
"""

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from nonebot import logger

from services import llm as llm_mod

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

_URL_RE = re.compile(r"https?://[^\s<>\"'）)】〕，。！？、]+", re.I)

# 平台 → (域名, 显示名, 类型, 建议)
_PLATFORMS = (
    (("bilibili.com", "b23.tv"), "B站", "视频",
     "要看内容调 video_understand；要扒音频翻唱调 sing"),
    (("music.163.com", "163cn.tv"), "网易云音乐", "音乐",
     "要翻唱直接调 sing(song=歌名)，不用先下音频"),
    (("y.qq.com", "music.qq.com", "i.y.qq.com"), "QQ音乐", "音乐",
     "要翻唱直接调 sing(song=歌名)"),
    (("kugou.com",), "酷狗", "音乐", "要翻唱直接调 sing(song=歌名)"),
    (("kuwo.cn",), "酷我", "音乐", "要翻唱直接调 sing(song=歌名)"),
    (("music.apple.com", "spotify.com"), "海外音乐平台", "音乐",
     "音源多半拿不到，先告诉用户「这个平台我没法直接下」"),
    (("youtube.com", "youtu.be"), "YouTube", "视频",
     "用 open_link(mode='audio') 扒音频翻唱，或 mode='video' 下视频"),
    (("douyin.com", "v.douyin.com", "iesdouyin.com", "kuaishou.com"), "短视频", "视频",
     "用 open_link(mode='audio'/'video') 让 yt-dlp 取；取不到就如实说"),
    # 2026-12-08 用户：「包括 pixiv 搜图各种，我们的链接用法是多种多样的。」
    (("pixiv.net", "pixiv.jp", "i.pximg.net"), "Pixiv", "图片",
     "看原图/找同类调 pixiv_search；画这个角色调 draw_from_pixiv；"
     "只读作品说明用 web_fetch"),
    (("zhihu.com", "mp.weixin.qq.com", "juejin.cn", "csdn.net"), "图文", "文章",
     "直接读正文回答就行"),
)

_MEDIA_EXT = {
    ".mp3": "audio", ".m4a": "audio", ".wav": "audio", ".flac": "audio",
    ".aac": "audio", ".ogg": "audio",
    ".mp4": "video", ".mov": "video", ".webm": "video", ".mkv": "video",
    ".jpg": "image", ".jpeg": "image", ".png": "image", ".gif": "image",
    ".webp": "image",
}
_KIND_CN = {"audio": "音频", "video": "视频", "image": "图片"}

_TEMP = Path("data/temp_media")
_MAX_DL = 60 * 1024 * 1024

# 抖音/TikTok 现在要 cookies 才给看（yt-dlp: "Fresh cookies are needed"）。
# 把浏览器导出的 cookies.txt 放到 data/yt_cookies.txt，或设 YTDLP_COOKIES 指过去。
_COOKIE_FILE = (os.getenv("YTDLP_COOKIES", "").strip()
                or ("data/yt_cookies.txt"
                    if Path("data/yt_cookies.txt").exists() else ""))


def _clean(t, n: int = 160) -> str:
    """网页正文常有成片空行，压成一行再截断，不然 160 字全是换行。"""
    t = re.sub(r"[ \t\r\f\v]+", " ", str(t or ""))
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()[:n]


async def _page_title(url: str) -> str:
    """兜底拿 <title>（B 站 view 接口风控 412 时用）。"""
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=True,
                                     headers={"User-Agent": _UA}) as c:
            r = await c.get(url)
        m = re.search(r"<title[^>]*>(.*?)</title>", r.text[:200000], re.I | re.S)
        t = _clean(m.group(1) if m else "", 80)
        # 风控/验证页的标题（「出错啦! - bilibili.com」）没有信息量，别当成视频标题
        if re.search(r"出错|错误|验证|风控|安全|访问异常|404|403", t):
            return ""
        return t
    except Exception:
        return ""


def _pick_url(text: str) -> str:
    m = _URL_RE.search(str(text or ""))
    return (m.group(0).rstrip(".,;:!?)]}，。；：！？）】〕") if m else "")


def _host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _platform_of(url: str) -> tuple:
    host = _host_of(url)
    for hosts, name, kind, tip in _PLATFORMS:
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name, kind, tip
    return "", "", ""


async def _expand(url: str) -> str:
    """短链跟一次 302，拿到真实地址（b23.tv / v.douyin.com 这类）。"""
    host = _host_of(url)
    if not host or not re.search(r"(^|\.)(b23\.tv|v\.douyin\.com|163cn\.tv|youtu\.be)$", host):
        return url
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=True,
                                     headers={"User-Agent": _UA}) as c:
            r = await c.get(url)
        return str(r.url) or url
    except Exception as e:
        logger.debug(f"[OPEN_LINK] 短链展开失败: {type(e).__name__}: {e}")
        return url


async def _download(url: str) -> tuple:
    """直链媒体下载到本地，返回 (路径, 错误)。"""
    ext = Path(urlparse(url).path).suffix.lower()
    if ext not in _MEDIA_EXT:
        return "", "不是能直接下的媒体"
    _TEMP.mkdir(parents=True, exist_ok=True)
    out = _TEMP / f"link_{int(time.time())}{ext}"
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                     headers={"User-Agent": _UA}) as c:
            async with c.stream("GET", url) as r:
                if r.status_code != 200:
                    return "", f"HTTP {r.status_code}"
                n = 0
                with open(out, "wb") as f:
                    async for chunk in r.aiter_bytes(65536):
                        n += len(chunk)
                        if n > _MAX_DL:
                            break
                        f.write(chunk)
        if n > _MAX_DL:
            out.unlink(missing_ok=True)
            return "", "文件太大（>60MB），不下"
        if out.stat().st_size < 1024:
            out.unlink(missing_ok=True)
            return "", "下下来是空的"
        return str(out), ""
    except Exception as e:
        return "", f"{type(e).__name__}: {e}"


# 抖音单独走浏览器（yt-dlp 的 aweme detail 接口现在要 a_bogus 签名，
# cookie 再新鲜也返回空，报 "Fresh cookies ... are needed"）。
# 我们有个常驻登录态浏览器，直接从播放器抓 media-video / media-audio 两条流再合并。
_DY_HOSTS = ("douyin.com", "iesdouyin.com")


def _is_dy(url: str) -> bool:
    host = _host_of(url)
    return any(host == h or host.endswith("." + h) for h in _DY_HOSTS)


async def _dy(url: str, mode: str = "info") -> tuple:
    """调 scripts/dy_download.py。返回 (dict 或 路径, 错误)。"""
    _TEMP.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "scripts/dy_download.py", url]
    if mode == "info":
        cmd.append("--info")
        out = ""
    else:
        out = str(_TEMP / f"dy_{int(time.time())}.mp4")
        cmd += ["-o", out]
        if mode == "audio":
            cmd.append("--audio")
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        so, se = await asyncio.wait_for(
            proc.communicate(), timeout=60 if mode == "info" else 240)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return None, "取超时（浏览器慢或风控）"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"

    text = (so or b"").decode("utf-8", "ignore")
    if mode == "info":
        for line in text.splitlines():
            if line.startswith("INFO_JSON:"):
                try:
                    return json.loads(line[len("INFO_JSON:"):]), ""
                except Exception:
                    break
        err = (se or b"").decode("utf-8", "ignore")[-200:]
        return None, f"没取到信息 {err}"
    if out and Path(out).exists() and Path(out).stat().st_size > 1024:
        return out, ""
    err = (se or b"").decode("utf-8", "ignore")[-200:]
    return None, f"没下下来 {err}"


_YT_HOSTS = ("youtube.com", "youtu.be", "douyin.com", "iesdouyin.com",
             "kuaishou.com", "tiktok.com")


def _is_yt(url: str) -> bool:
    host = _host_of(url)
    return any(host == h or host.endswith("." + h) for h in _YT_HOSTS)


async def _ytdlp(url: str, mode: str = "info") -> tuple:
    """yt-dlp 取信息 / 下音频 / 下视频。返回 (dict 或 路径, 错误)。"""
    _TEMP.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    if mode == "info":
        args = ["yt-dlp", "--no-warnings", "--no-playlist", "--dump-json"]
        tpl = ""
    elif mode == "audio":
        tpl = str(_TEMP / f"yt_{stamp}.%(ext)s")
        args = ["yt-dlp", "--no-warnings", "--no-playlist",
                "-x", "--audio-format", "mp3", "-o", tpl]
    else:
        tpl = str(_TEMP / f"yt_{stamp}.%(ext)s")
        args = ["yt-dlp", "--no-warnings", "--no-playlist",
                "-f", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b", "-o", tpl]
    if _COOKIE_FILE and os.path.exists(_COOKIE_FILE):
        args[1:1] = ["--cookies", _COOKIE_FILE]
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, url,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(
            proc.communicate(), timeout=40 if mode == "info" else 180)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return None, "取超时（网络慢或平台风控）"
    except FileNotFoundError:
        return None, "服务器没装 yt-dlp"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"

    if mode == "info":
        try:
            d = json.loads(out.decode("utf-8", "ignore").strip().splitlines()[0])
            return {"title": d.get("title") or "", "duration": d.get("duration"),
                    "uploader": d.get("uploader") or "", "id": d.get("id") or ""}, ""
        except Exception:
            msg = (err.decode("utf-8", "ignore") or "").strip().splitlines()
            return None, (msg[-1][:120] if msg else "yt-dlp 没返回内容")
    # 下载：找产物
    for f in sorted(_TEMP.glob(f"yt_{stamp}.*")):
        if f.stat().st_size > 1024:
            return str(f), ""
    msg = (err.decode("utf-8", "ignore") or "").strip().splitlines()
    return None, (msg[-1][:120] if msg else "没下下来")


async def _tool_open_link(args: dict) -> str:
    raw = str(args.get("url") or "").strip()
    url = _pick_url(raw) or raw
    if not url.startswith("http"):
        try:
            ev = llm_mod.TOOL_CTX.get("event")
            url = _pick_url(ev.get_plaintext() if ev else "")
        except Exception:
            url = ""
    if not url:
        return "没看到链接。把要看的地址发我。"

    url = await _expand(url)
    mode = str(args.get("mode") or "info").strip().lower()
    name, kind, tip = _platform_of(url)
    ext = Path(urlparse(url).path).suffix.lower()
    direct = _MEDIA_EXT.get(ext, "")

    lines = [f"· 地址：{url[:120]}"]
    if name:
        lines.append(f"· 平台：{name}（{kind}）")
    elif direct:
        lines.append(f"· 类型：直链{_KIND_CN.get(direct, '文件')}")
    else:
        lines.append("· 平台：普通网页")

    # ① 直链媒体 → 直接下
    if direct:
        path, err = await _download(url)
        if path:
            lines.append(f"· 已下到本地：{path}")
            how = "image" if direct == "image" else ("file" if direct == "audio" else "video")
            lines.append(f"· 要发出去就调 send({how}='{path}')")
        else:
            lines.append(f"· 下载失败：{err}")
        return "\n".join(lines)

    # ①a 万能下载：任何链接、任何平台，都走这一条（2026-12-08）
    #     以前只有抖音/YouTube 能下，未知站点直接「不能下载」。
    if mode in ("audio", "video"):
        path, err, how = await _universal_fetch(url, mode)
        if path:
            lines.append(f"· 已下载（{mode}，走 {how}）：{path}")
            lines.append("· 下下来了就能自己选下一步：")
            lines.append("  · 要翻唱/复读 → sing(song=歌名)，或直接 send(file=路径)")
            lines.append("  · 要看画面讲了什么 → video_summary(path=路径)（本地文件直接抽帧）")
            lines.append("  · 要发出去 → send(video=路径) 或 send(file=路径)")
        else:
            lines.append(f"· 下载失败：{err}")
            lines.append("· 兜底：读正文用 web_fetch；只想看是什么用 open_link 默认")
        return "\n".join(lines)

    # ①b 抖音（info 模式）：常驻浏览器抓流
    if _is_dy(url):
        if False:
            if path:
                lines.append(f"· 已下载（{mode}）：{path}")
                how = "file" if mode == "audio" else "video"
                lines.append(f"· 要发出去就调 send({how}='{path}')")
            else:
                lines.append(f"· 下载失败：{err}")
                lines.append("· 兜底：先确认 data/yt_cookies.txt 还在、"
                             "scripts/dy_browser.py 在跑")
            return "\n".join(lines)
        info, err = await _dy(url, "info")
        if info:
            lines.append(f"· 标题：{_clean(info.get('title'), 80)}")
            try:
                _d = int(float(info.get("duration") or 0))
                if _d:
                    lines.append(f"· 时长：{_d // 60}分{_d % 60}秒")
            except Exception:
                pass
            lines.append("· 这条能怎么用（**按他要什么选**，别默认一条路）：")
            lines.append("  · 读正文 / 做题 / 查内容 → web_fetch")
            lines.append("  · 要听 / 翻唱 / 复读 → open_link(mode='audio') 下音频")
            lines.append("  · 要看画面讲了什么 → video_summary（抽帧 + 视觉总结）")
            lines.append("  · 只要标题/时长/平台 → 现在这个就够了")
        else:
            lines.append(f"· 取不到信息：{err}")
            lines.append("· 兜底：确认登录态还在（scripts/dy_browser.py status）")
        return "\n".join(lines)

    # ①b YouTube / 抖音 / TikTok → yt-dlp（服务器在香港，YouTube 能直连）
    if _is_yt(url):
        if mode in ("audio", "video"):
            path, err = await _ytdlp(url, mode)
            if path:
                lines.append(f"· 已下载（{mode}）：{path}")
                how = "file" if mode == "audio" else "video"
                lines.append(f"· 要发出去就调 send({how}='{path}')")
            else:
                lines.append(f"· 下载失败：{err}")
                lines.append(f"· 兜底：{tip}")
            return "\n".join(lines)
        info, err = await _ytdlp(url, "info")
        if info:
            lines.append(f"· 标题：{_clean(info.get('title'), 80)}")
            if info.get("uploader"):
                lines.append(f"· 作者：{info.get('uploader')}")
            if info.get("duration"):
                try:
                    _d = int(float(info["duration"]))
                    lines.append(f"· 时长：{_d // 60}分{_d % 60}秒")
                except Exception:
                    pass
            lines.append("· 这条能怎么用（**按他要什么选**，别默认一条路）：")
            lines.append("  · 读正文 / 做题 / 查内容 → web_fetch")
            lines.append("  · 要听 / 翻唱 / 复读 → open_link(mode='audio') 下音频")
            lines.append("  · 要看画面讲了什么 → video_summary（抽帧 + 视觉总结）")
            lines.append("  · 只要标题/时长/平台 → 现在这个就够了")
        else:
            lines.append(f"· 取不到信息：{err}")
            if "cookie" in str(err).lower():
                lines.append("· 抖音/TikTok 要 cookies：把 cookies.txt 放到 data/yt_cookies.txt"
                             "（或设 YTDLP_COOKIES）就能取；现在没有就只能如实说拿不到")
            lines.append(f"· 兜底：{tip}")
        return "\n".join(lines)

    # ② B 站 → 拿标题/简介，内容再交给 video_understand
    if name == "B站":
        try:
            from services import link_preview
            d = await link_preview.bili_detail(url) or {}
            if d.get("title"):
                lines.append(f"· 标题：{d.get('title')}")
            if d.get("desc"):
                lines.append(f"· 简介：{_clean(d.get('desc'))}")
            if d.get("duration"):
                lines.append(f"· 时长：{d.get('duration')}")
            if not d.get("title"):
                _t = await _page_title(url)
                if _t:
                    lines.append(f"· 标题：{_t}（接口风控，从页面拿的）")
        except Exception as e:
            lines.append(f"· 详情没拿到（{type(e).__name__}）")
        lines.append(f"· 下一步：{tip}")
        return "\n".join(lines)

    # ③ 音乐平台 → 抓标题，别真去下音频（翻唱链路自己会找音源）
    if kind == "音乐":
        try:
            from services import web_page
            page = await web_page.fetch_page(url) or {}
            if page.get("title"):
                lines.append(f"· 标题：{page.get('title')}")
            if page.get("text"):
                lines.append(f"· 页面摘要：{_clean(page.get('text'))}")
        except Exception:
            pass
        if not any(x.startswith("· 标题") for x in lines):
            lines.append("· 标题：没拿到（这个平台的页面要跑 JS）")
        lines.append(f"· 下一步：{tip}")
        return "\n".join(lines)

    # ⑤ 其它 → 当网页读
    try:
        from services import web_page
        page = await web_page.fetch_page(url) or {}
        if page.get("title"):
            lines.append(f"· 标题：{page.get('title')}")
        if page.get("text"):
            lines.append(f"· 正文节选：{_clean(page.get('text'), 600)}")
        elif page.get("error"):
            lines.append(f"· 抓不到正文：{page.get('error')}")
    except Exception as e:
        lines.append(f"· 抓取失败：{type(e).__name__}")
    if tip:
        lines.append(f"· 下一步：{tip}")
    return "\n".join(lines)


# ---------------- B 站专用：走已有那条完整链路（含字幕） ----------------
# 2026-12-08：B 站对 yt-dlp 返回 412（反爬），但它本来就有自己的实现：
#   link_preview.bili_detail → cid/buvid/标题/简介
#   bili_subtitle_segments → 字幕（总结质量的关键）+ 关键帧时间点
#   video_understand.download_video → 分段下载（带 buvid cookie）
#   sample_frames(key_times) → 均匀帧 + 字幕处高清帧
# 这条路和 plugins/chat 的 _video_worker 完全一致，别自己再造。
_BILI_HOSTS = ("bilibili.com", "b23.tv")


def _is_bili(url: str) -> bool:
    host = _host_of(url)
    return any(host == h or host.endswith("." + h) for h in _BILI_HOSTS)


async def _bili_summary(url: str) -> str:
    """B 站视频 → 下载 → 抽帧（含字幕关键帧）→ 视觉 → 总结。失败返回 ""。"""
    try:
        from services import video_understand as _vu
        from services.link_preview import (bili_detail, bili_subtitle_segments,
                                           bili_cid)
    except Exception:
        return ""
    try:
        detail = await bili_detail(url) or {}
        bvid = detail.get("bvid") or _vu.extract_bvid(url)
        buvid = detail.get("buvid") or ""
        cid = int(detail.get("cid") or 0) or await bili_cid(bvid, buvid)
        if not bvid or not cid:
            return ""
        title = detail.get("title") or ""
        desc = detail.get("desc") or ""
        segs = await bili_subtitle_segments(bvid, cid, buvid)
        subtitle = "".join(t for _, _, t in segs).strip()[:4000]
        key_times = _vu.key_times_from_segments(segs)
        task_dir = _vu.DATA_ROOT / f"{bvid}_{int(time.time())}"
        path = await _vu.download_video(bvid, cid, task_dir, buvid=buvid)
        if not path:
            return ""
        frames = await _vu.sample_frames(path, task_dir, key_times=key_times)
        if not frames:
            return ""
        fdesc = await _vu.understand_frames(frames, title=title)
        if not fdesc:
            return ""
        summ = await _vu.summarize(title, desc, fdesc, subtitle)
        return summ or ("（按抽帧看到的内容）\n" + fdesc)
    except Exception as e:
        try:
            logger.debug(f"[VIDEO_SUMMARY] B站链路失败: {type(e).__name__}: {e}")
        except Exception:
            pass
        return ""

# ---------------- 万能下载（2026-12-08） ----------------
# 用户：「给她一个万能下载，单个 url 下载，原有里面加几个 if，
#        避免她遇到未知的 url 发现下载不了。只要下载下来了，
#        她就可以选择翻唱、发图或者看视频。skill 不能硬逻辑死用。」
#
# 顺序：直链 → 平台特化 → yt-dlp（支持上千站点）→ 页面嗅探 → 才认输。
# 返回 (路径, 错误, 用了哪招)。成功时 err 为空。
_IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


async def _sniff_media(url: str, want: str) -> tuple:
    """页面里找 media：<video src> / <audio src> / og:video / og:image。

    有些站点 yt-dlp 不认，但 HTML 里就摆着直链（博客、图床、自制站）。
    """
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers={"User-Agent": _UA},
                                     trust_env=False) as c:
            r = await c.get(url)
            html = r.text[:400000]
    except Exception as e:
        return "", f"读页面失败 {type(e).__name__}", ""

    pats = []
    if want == "image":
        pats = [r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                r'<img[^>]+src=["\']([^"\']+\.(?:jpg|jpeg|png|gif|webp))']
    elif want == "audio":
        pats = [r'<meta[^>]+property=["\']og:audio["\'][^>]+content=["\']([^"\']+)',
                r'<audio[^>]+src=["\']([^"\']+)',
                r'<source[^>]+src=["\']([^"\']+\.(?:mp3|m4a|aac|ogg))']
    else:
        pats = [r'<meta[^>]+property=["\']og:video["\'][^>]+content=["\']([^"\']+)',
                r'<video[^>]+src=["\']([^"\']+)',
                r'<source[^>]+src=["\']([^"\']+\.(?:mp4|webm|m3u8))']

    for pat in pats:
        m = re.search(pat, html, re.I)
        if not m:
            continue
        u = m.group(1).strip()
        if u.startswith("//"):
            u = "https:" + u
        elif u.startswith("/"):
            from urllib.parse import urljoin
            u = urljoin(url, u)
        if not u.startswith("http"):
            continue
        path, err = await _download(u)
        if path:
            return path, "", "页面嗅探"
    return "", "页面里没找到可下的媒体", ""


async def _universal_fetch(url: str, want: str = "video") -> tuple:
    """不管什么链接，尽量把东西弄下来。返回 (路径, 错误, 用了哪招)。"""
    # 2026-12-08：短链必须先展开。b23.tv / v.douyin.com 直接丢给 yt-dlp，
    # B 站会返回 412（那是跳转页，不是视频页）。
    try:
        url = await _expand(url) or url
    except Exception:
        pass
    _TEMP.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    ext = Path(urlparse(url).path).suffix.lower()

    # ① 直链：本来就是媒体文件
    if ext in _MEDIA_EXT:
        path, err = await _download(url)
        return path, ("" if path else err), "直链"

    # ② 平台特化：抖音必须走登录态浏览器（yt-dlp 的接口要 a_bogus）
    if _is_dy(url):
        path, err = await _dy(url, want)
        if path:
            return path, "", "抖音浏览器"
        # 抖音失败也继续往下试，别直接认输

    # ②b B 站：yt-dlp 会 412，走它自己的分段下载
    if want == "video" and _is_bili(url):
        try:
            from services import video_understand as _vu
            from services.link_preview import bili_detail, bili_cid
            detail = await bili_detail(url) or {}
            bvid = detail.get("bvid") or _vu.extract_bvid(url)
            buvid = detail.get("buvid") or ""
            cid = int(detail.get("cid") or 0) or await bili_cid(bvid, buvid)
            if bvid and cid:
                out_dir = _TEMP / f"bili_{int(time.time())}"
                p2 = await _vu.download_video(bvid, cid, out_dir, buvid=buvid)
                if p2:
                    return str(p2), "", "B站分段下载"
        except Exception:
            pass

    # ③ yt-dlp：YouTube / 酷狗 / 网易云 / 上千站点
    path, err = await _ytdlp(url, want)
    if path:
        return path, "", "yt-dlp"

    # ④ 页面嗅探
    path, err2, _how2 = await _sniff_media(url, want)
    if path:
        return path, "", "页面嗅探"

    return "", f"yt-dlp: {err}；嗅探: {err2}", ""

# ---------------- 抖音视频：下载 → 抽帧 → 看图 → 总结 ----------------
# 2026-12-07 用户：「我们不是有 videozoom 吗，走 B 站看视频思路就好了啊。」
# B 站那条路是 video_understand（算力机 video cap）。抖音没有对应工具，
# 而且算力机现在上报的 caps 里没有 video，所以 video_understand 被判离线。
# 这里用本机能力补上同一条思路：
#   ① scripts/dy_download.py（登录态浏览器抓 DASH 双流 + ffmpeg 合并）
#   ② ffmpeg 按间隔抽 6 帧
#   ③ 复用 vision_agent.describe_image_bytes 逐帧描述（云端 qwen-VL）
#   ④ 拼成一段「这段视频里发生了什么」给主模型

# ---------------- 视频总结：串行队列（2026-12-08） ----------------
# 用户：「扛不住就走异步吧，一个一个来。」
#
# 为什么必须串行：一次视频总结 = 下载 20~30MB + ffmpeg 全片解码 + 12 次视觉调用，
# 在 2 核 / 3.5G 无 swap 的机器上，两个并发就 OOM（12-08 01:20 就是这么挂的，
# bot 冻结 1 小时 38 分）。
#
# 做法：全局一条 asyncio.Queue + 一个 worker，同一时刻只跑一个。
# 排队后立刻返回「已排队」，跑完走 media_tasks.finish() 唤醒一轮对话正式回答。
_VIDEO_Q = None
_VIDEO_WORKER = None
_VIDEO_LOCK = None


def _video_queue():
    global _VIDEO_Q
    if _VIDEO_Q is None:
        _VIDEO_Q = asyncio.Queue()
    return _VIDEO_Q


def _ensure_worker() -> None:
    global _VIDEO_WORKER
    try:
        loop = asyncio.get_running_loop()
    except Exception:
        return
    if _VIDEO_WORKER is None or _VIDEO_WORKER.done():
        _VIDEO_WORKER = loop.create_task(_video_worker())


async def _video_worker() -> None:
    """一个一个来：取一个跑完再取下一个。"""
    q = _video_queue()
    while True:
        tid, url, path = await q.get()
        try:
            try:
                from services import media_tasks as _mt
                _mt.start(tid)
            except Exception:
                _mt = None
            out = await _run_video_summary(url=url, path=path)
            try:
                if _mt is not None:
                    _mt.finish(tid, out, ok=bool(out))
            except Exception:
                pass
        except Exception as e:
            try:
                from services import media_tasks as _mt2
                _mt2.finish(tid, f"看视频失败：{type(e).__name__}: {e}",
                            ok=False, why=str(e)[:80])
            except Exception:
                pass
        finally:
            q.task_done()


async def _run_video_summary(*, url: str = "", path: str = "") -> str:
    """真正干活的：本地文件或任意链接 → 抽帧 → 视觉 → 总结。"""
    import time as _t

    _TEMP.mkdir(parents=True, exist_ok=True)
    stamp = int(_t.time())

    if path and Path(path).exists() and Path(path).stat().st_size > 10240:
        mp4 = Path(path)
        path_in = path
    else:
        path_in = ""
        if not url:
            return "没给链接也没给本地文件路径。"
        # B 站有字幕，走专用链路总结质量更高（yt-dlp 对它还会 412）
        if _is_bili(url):
            _bs = await _bili_summary(url)
            if _bs:
                return _bs
        got, err, how = await _universal_fetch(url, "video")
        if not got:
            return f"视频没下下来（{err}）。可以先用 open_link 看清它是什么。"
        mp4 = Path(got)
        if how:
            logger.debug(f"[VIDEO_SUMMARY] 下载方式：{how}")

    try:
        from services import video_understand as _vu
    except Exception as e:
        return f"视频 skill 不可用：{type(e).__name__}: {e}"

    out_dir = _TEMP / f"vs_{stamp}_frames"
    try:
        frames = await _vu.sample_frames(mp4, out_dir, max_frames=12)
    except Exception as e:
        return f"抽帧失败：{type(e).__name__}: {e}"
    if not frames:
        return "视频下下来了但抽不到帧（可能纯音频或时长太短）。"

    try:
        frame_desc = await _vu.understand_frames(frames, title="")
    except Exception:
        frame_desc = ""
    if not frame_desc:
        return "抽到帧了但视觉模型没给描述（VISION_PROVIDER 可能没配齐）。"

    try:
        summ = await _vu.summarize("视频", "", frame_desc, "")
    except Exception:
        summ = ""

    try:
        if not path_in:
            mp4.unlink(missing_ok=True)
        for f in out_dir.glob("*.jpg"):
            f.unlink(missing_ok=True)
    except Exception:
        pass

    if summ:
        return summ
    return ("（按每 5 秒抽帧看到的内容，时间顺序）\n" + frame_desc)


async def _tool_video_summary(args: dict) -> str:
    """看视频画面。**排队**：同一时刻只跑一个，跑完唤醒她回答。"""
    global _VIDEO_LOCK

    args = args or {}
    path_in = str(args.get("path") or "").strip()
    url = str(args.get("url") or "").strip()
    if not path_in and not url:
        url = _pick_url(str(TOOL_CTX.get("text") or ""))
    if not path_in and not url:
        return "没给链接也没给本地文件路径。"

    # ① 记账 + 入队（跑完 media_tasks.finish 会唤醒一轮对话）
    try:
        from services import media_tasks as _mt
        ev = TOOL_CTX.get("event")
        bot = TOOL_CTX.get("bot")
        gid = str(getattr(ev, "group_id", "") or "")
        uid = str(getattr(ev, "user_id", "") or "")
        session_key = (f"group_{gid}" if gid else f"private_{uid}")
        mid = str(getattr(ev, "message_id", "") or "")
        name = ""
        try:
            name = str(getattr(ev, "sender", None).card
                       or getattr(ev, "sender", None).nickname or "")
        except Exception:
            name = ""
        t = _mt.create(kind="video", session_key=session_key, mid=mid,
                       qq=uid, name=name, gid=gid, req_mid=mid,
                       event=ev, bot=bot)
        if t:
            q = _video_queue()
            q.put_nowait((t["id"], url, path_in))
            _ensure_worker()
            _n = max(1, q.qsize())
            return (f"已排上看视频（前面还有 {_n - 1} 个），"
                    "看完我再说，不用你等。")
    except Exception as e:
        logger.debug(f"[VIDEO_SUMMARY] 排队失败，退回同步: {type(e).__name__}: {e}")

    # ② 退路：同步，但用锁串行，绝不并发
    try:
        if _VIDEO_LOCK is None:
            _VIDEO_LOCK = asyncio.Lock()
        async with _VIDEO_LOCK:
            return await _run_video_summary(url=url, path=path_in)
    except Exception as e:
        return f"看视频失败：{type(e).__name__}: {e}"


llm_mod.register_tool(
    {
        "type": "function",
        "function": {
            "name": "video_summary",
            "description": (
                "看视频的**画面**：本地下载（不在线播放）→ 每 5 秒均匀抽帧 → "
                "视觉逐帧描述 → 总结。"
                "**不挑平台**：给 url 走万能下载（抖音/B站/YouTube/任意站点），"
                "给 path 直接用本地文件（open_link 下完之后复用，别下第二遍）。"
                "只在他要「视频讲了什么 / 总结一下 / 这视频啥内容」时才用；"
                "想听歌翻唱用 open_link(mode='audio')，只想知道链接是什么用 open_link 默认。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string",
                            "description": "视频链接；不填就取当前消息里的第一条"},
                    "path": {"type": "string",
                             "description": "本地视频文件路径（优先于 url，省得再下一遍）"},
                },
            },
        },
    },
    _tool_video_summary,
    scope=("private", "group"),
)
