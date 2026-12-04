import asyncio
import os
from pathlib import Path

from services import media_skills


class FakeBot:
    async def send(self, ev, segs):
        for s in segs:
            data = getattr(s, "data", {}) or {}
            f = str(data.get("file") or "").replace("file://", "")
            print("SEG", s.type, data.get("text") or f,
                  "exists", os.path.exists(f) if f else "")


async def main():
    info = {"url": "https://b23.tv/zYW3D9O"}
    task = {"event": None, "mid": ""}
    detail, sent = await media_skills._card_audio_repeat(info, FakeBot(), task)
    print("DETAIL", detail, "SENT", sent)


asyncio.run(main())
