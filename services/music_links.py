# services/music_links.py
"""音乐卡片链接 → 平台 + 免费直链（不登录、不带用户 cookie）。

用户 2026-11-30：引用 QQ 音乐 / 酷狗 的分享卡片点歌，也要能拉下来走翻唱。
先只保证免费歌：QQ 音乐 128k、酷狗 play_url；
VIP / 版权限制拿不到直链时诚实报错，让她换歌或等主人配 cookie。

网易云不在这里解析：song_cover 已有整套解析（含 163cn.tv 短链），
这里只负责识别平台，直链交给 run_cover 原路径。
"""
import random
import re
import uuid
from urllib.parse import unquote

import httpx

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

_NETEASE_RE = re.compile(r"(music\.163\.com|163cn\.tv|y\.music\.163\.com)", re.I)
_QQ_MID_RE = re.compile(r"(?:songmid=|/songDetail/)([0-9A-Za-z]{14})")
_KG_HASH_RE = re.compile(r"[?&#]hash=([0-9A-Fa-f]{32})")
_KG_HASH_JSON_RE = re.compile(r'"hash"\s*:\s*"([0-9A-Fa-f]{32})"')
_KG_ALBUM_RE = re.compile(r"[?&#]album_id=(\d+)")


def detect(text: str) -> str:
    """链接属于哪个平台：netease / qq / kugou / 空串。"""
    s = unquote(str(text or ""))
    if _NETEASE_RE.search(s):
        return "netease"
    if _QQ_MID_RE.search(s):
        return "qq"
    if "kugou.com" in s:
        return "kugou"
    return ""


# 文本里抠 URL：注意分享文案里常用 \xa0（不换行空格）夹着链接
_URL_RE = re.compile(r"https?://[^\s\u3000\]\)\"'，。！？、；;]+", re.I)


def first_music_link(text: str) -> str:
    """从一段聊天文字里找出第一条音乐链接（网易云/QQ音乐/酷狗）。

    2026-12-03 真机：老大直接发「《无名之花》: https://163cn.tv/bmn172Ay」，
    模型只把歌名传给 sing → 网易云按歌名搜到同名不同歌（唱成《无名之辈》）。
    入口层先把链接捞出来，就不依赖模型记不记得带 URL。
    """
    s = unquote(str(text or ""))
    for m in _URL_RE.finditer(s):
        u = m.group(0).rstrip(".,;!?)）】")
        if detect(u):
            return u
    return ""


def _fail(platform: str, error: str, title: str = "", singer: str = "") -> dict:
    return {"ok": False, "platform": platform, "url": "",
            "title": title, "singer": singer, "error": error}


async def resolve(text: str) -> dict:
    """QQ 音乐 / 酷狗链接 → {ok, platform, url, title, singer, error}。"""
    plat = detect(text)
    if plat == "qq":
        return await _qq_resolve(text)
    if plat == "kugou":
        return await _kugou_resolve(text)
    return _fail(plat, "没认出是哪个平台的音乐")


async def _qq_resolve(text: str) -> dict:
    m = _QQ_MID_RE.search(unquote(str(text or "")))
    if not m:
        return _fail("qq", "链接里没有 songmid")
    mid = m.group(1)
    guid = str(random.randint(10 ** 9, 10 ** 10 - 1))
    payload = {
        "comm": {"ct": 24, "cv": 0, "uin": "0", "format": "json"},
        "req_0": {"module": "music.pf_song_detail_svr",
                  "method": "get_song_detail_yqq",
                  "param": {"song_mid": mid}},
        "req_1": {"module": "vkey.GetVkeyServer",
                  "method": "CgiGetVkey",
                  "param": {"guid": guid, "songmid": [mid], "songtype": [0],
                            "uin": "0", "loginflag": 1, "platform": "20"}},
    }
    try:
        async with httpx.AsyncClient(timeout=15, headers={
                "User-Agent": _UA, "Referer": "https://y.qq.com/"}) as c:
            d = (await c.post("https://u.y.qq.com/cgi-bin/musicu.fcg",
                              json=payload)).json()
    except Exception as e:
        return _fail("qq", f"{type(e).__name__}: {e}")
    ti = (((d.get("req_0") or {}).get("data") or {}).get("track_info") or {})
    title = str(ti.get("name") or "").strip()
    singer = "、".join(str(s.get("name") or "").strip()
                      for s in (ti.get("singer") or []) if s.get("name"))
    vd = ((d.get("req_1") or {}).get("data") or {})
    purl = str(((vd.get("midurlinfo") or [{}])[0]).get("purl") or "")
    sip = str((vd.get("sip") or [""])[0] or "")
    url = sip + purl if purl else ""
    if not url:
        return _fail("qq", "这首拿不到免费直链（可能要 VIP）", title, singer)
    return {"ok": True, "platform": "qq", "url": url,
            "title": title or mid, "singer": singer, "error": ""}


async def _kugou_resolve(text: str) -> dict:
    s = unquote(str(text or ""))
    m = _KG_HASH_RE.search(s)
    album = (_KG_ALBUM_RE.search(s).group(1)
             if _KG_ALBUM_RE.search(s) else "")
    title = singer = url = ""
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": _UA}) as c:
        if not m:
            # mixsong 短码链接：页面里才有 FileHash
            try:
                page = (await c.get(s if s.startswith("http") else f"https://{s}")).text
            except Exception as e:
                return _fail("kugou", f"{type(e).__name__}: {e}")
            m = _KG_HASH_RE.search(page) or _KG_HASH_JSON_RE.search(page)
        if not m:
            return _fail("kugou", "链接里没有 hash")
        h = m.group(1)
        # 1) 移动端接口：免费歌一般直接给 url
        try:
            d = (await c.get("https://m.kugou.com/app/i/getSongInfo.php",
                             params={"cmd": "playInfo", "hash": h,
                                     "from": "mkugou"})).json()
            url = str(d.get("url") or "")
            title = str(d.get("songName") or "").strip()
            singer = str(d.get("singerName") or "").strip()
        except Exception:
            pass
        # 2) 兜底：网页播放接口，设备 cookie 现场生成（不是登录 cookie）
        if not url:
            mid = uuid.uuid4().hex
            dfid = uuid.uuid4().hex[:20]
            try:
                d2 = (await c.get("https://wwwapi.kugou.com/yy/index.php",
                                  params={"r": "play/getdata", "hash": h,
                                          "album_id": album, "dfid": dfid,
                                          "mid": mid, "appid": "1014", "platid": "4"},
                                  cookies={"kg_mid": mid, "kg_dfid": dfid})).json()
                dd = d2.get("data") or {}
                url = str(dd.get("play_url") or "")
                title = title or str(dd.get("audio_name") or "").strip()
                singer = singer or str(dd.get("author_name") or "").strip()
            except Exception:
                pass
    if not url:
        return _fail("kugou", "这首拿不到免费直链（可能要 VIP）", title, singer)
    return {"ok": True, "platform": "kugou", "url": url,
            "title": title or h, "singer": singer, "error": ""}
