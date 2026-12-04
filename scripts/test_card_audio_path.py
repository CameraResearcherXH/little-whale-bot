import asyncio
import os
from pathlib import Path

from services import media_skills


class FakeBot:
    async def send(self, ev, segs):
        for s in segs:
            data = getattr(s, "data", {}) or {}
            f = str(data.get("file") or "").replace("file://", "")
            print("SEND_SEG", s.type, f, "exists", os.path.exists(f),
                  "size", os.path.getsize(f) if os.path.exists(f) else None)


async def fake_rvc(src, *, wait_sec=0):
    import shutil
    out = Path("data/temp_media/fake_rvc.mp3")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, out)
    return out, ""


async def main():
    media_skills.register_provider("rvc", fake_rvc)
    info = {"url": "https://b23.tv/UF7v3ha"}
    task = {"event": None, "mid": ""}
    detail, sent = await media_skills._card_audio_repeat(info, FakeBot(), task)
    print("DETAIL", detail, "SENT", sent)


asyncio.run(main())
