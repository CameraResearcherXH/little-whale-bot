import asyncio
import subprocess
from pathlib import Path

from services import link_preview as lp
from services import video_understand as vu


async def main():
    u = "https://b23.tv/UF7v3ha"
    d = await lp.bili_detail(u) or {}
    print({k: d.get(k) for k in ("title", "bvid", "cid", "duration", "buvid")})
    out = Path("data/temp_media/test_card_audio")
    p = await vu.download_video(
        str(d.get("bvid") or ""), int(d.get("cid") or 0), out,
        buvid=str(d.get("buvid") or ""))
    print("MP4", p, p.stat().st_size if p else None)
    if not p:
        return
    mp3 = out / "out.mp3"
    r = subprocess.run(
        ["ffmpeg", "-y", "-i", str(p), "-vn",
         "-acodec", "libmp3lame", "-b:a", "64k", str(mp3)],
        capture_output=True)
    print("FF", r.returncode, mp3.stat().st_size if mp3.exists() else None)


asyncio.run(main())
