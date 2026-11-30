# scripts/probe_music_links.py
"""音乐卡片链接解析探针（离线断言 + --live 实测）。

用法：
python3 scripts/probe_music_links.py                         # 离线：平台识别 / ID 提取
python3 scripts/probe_music_links.py --live <卡片链接>         # 联网：解析免费直链并试拉前 8KB

只验证「能不能拿到直链」，不跑翻唱、不碰 QQ。
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services import music_links as ml


def _ok(cond: bool, msg: str, fails: list) -> None:
    print(("OK   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def offline() -> int:
    fails: list = []
    cases = [
        ("https://music.163.com/song?id=186016", "netease"),
        ("https://163cn.tv/abc123", "netease"),
        ("https://y.music.163.com/m/song?id=186016&userid=1", "netease"),
        ("https://i.y.qq.com/n2/m/share/details/song.html?songmid=0039MnYb0qxYhV", "qq"),
        ("https://y.qq.com/n/ryqq/songDetail/0039MnYb0qxYhV", "qq"),
        ("https://www.kugou.com/song/#hash=8E1A1CDD2A6747B0A3AEF9B7A67A3FE1&album_id=1",
         "kugou"),
        ("https://www.kugou.com/mixsong/669o5red.html", "kugou"),
        ("https://www.bilibili.com/video/BV1xx411c7mD", ""),
        ("", ""),
    ]
    for url, want in cases:
        _ok(ml.detect(url) == want, f"detect({url[:56]!r}) -> {want!r}", fails)

    m = ml._QQ_MID_RE.search("...songmid=0039MnYb0qxYhV&x=1")
    _ok(bool(m and m.group(1) == "0039MnYb0qxYhV"), "QQ songmid 提取", fails)
    m = ml._KG_HASH_RE.search("...#hash=8E1A1CDD2A6747B0A3AEF9B7A67A3FE1")
    _ok(bool(m and m.group(1).upper() == "8E1A1CDD2A6747B0A3AEF9B7A67A3FE1"),
        "酷狗 hash 提取", fails)

    print(f"\n{'PROBE_OK' if not fails else 'PROBE_FAIL'} "
          f"{len(cases) + 2 - len(fails)}/{len(cases) + 2}")
    return 0 if not fails else 1


async def live(url: str) -> int:
    meta = await ml.resolve(url)
    print({k: v for k, v in meta.items() if k != "url"})
    if not meta.get("ok"):
        return 1
    print(f"直链：{meta['url'].split('?')[0][:120]}")
    import httpx
    async with httpx.AsyncClient(timeout=20) as c:
        async with c.stream("GET", meta["url"], follow_redirects=True,
                            headers={"User-Agent": ml._UA}) as r:
            got = 0
            async for chunk in r.aiter_bytes(8192):
                got += len(chunk)
                if got >= 8192:
                    break
    print(f"HTTP {r.status_code}，拉到 {got} 字节")
    return 0 if r.status_code == 200 and got > 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", metavar="URL", default="")
    a = ap.parse_args()
    if a.live:
        return asyncio.run(live(a.live))
    return offline()


if __name__ == "__main__":
    raise SystemExit(main())
