# services/local_tts.py
"""本地语音合成（没有算力机 IndexTTS / `NODE_TTS=0` 时用）。

两条路，按优先级：
  ① edge-tts（推荐，pip install edge-tts，免费、无需 key）
       LOCAL_TTS_VOICE=zh-CN-XiaoxiaoNeural
       LOCAL_TTS_RATE=+0%      # 语速
       LOCAL_TTS_PITCH=+0Hz    # 音调
       LOCAL_TTS_VOLUME=+0%
  ② 自己的命令（想接 GPT-SoVITS / Piper / 本地 IndexTTS 时）
       LOCAL_TTS_CMD=/path/to/tts.sh
       调用方式：`cmd <输出文件>`，正文从 stdin 传入；脚本自己写 mp3/wav。

输出统一落在 data/temp_tts/，调用方发完自行删除。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

OUT_DIR = Path(os.getenv("LOCAL_TTS_DIR", "data/temp_tts"))
VOICE = (os.getenv("LOCAL_TTS_VOICE", "zh-CN-XiaoxiaoNeural")
         or "zh-CN-XiaoxiaoNeural").strip()
RATE = (os.getenv("LOCAL_TTS_RATE", "+0%") or "+0%").strip()
PITCH = (os.getenv("LOCAL_TTS_PITCH", "+0Hz") or "+0Hz").strip()
VOLUME = (os.getenv("LOCAL_TTS_VOLUME", "+0%") or "+0%").strip()
CMD = (os.getenv("LOCAL_TTS_CMD", "") or "").strip()
TIMEOUT = max(5.0, float(os.getenv("LOCAL_TTS_TIMEOUT", "60") or 60))
KEEP = max(2, int(float(os.getenv("LOCAL_TTS_KEEP", "10") or 10)))


def _cleanup() -> None:
    try:
        files = sorted(OUT_DIR.glob("tts_*"), key=lambda p: p.stat().st_mtime)
        for p in files[:-KEEP]:
            p.unlink(missing_ok=True)
    except Exception:
        pass


def available() -> bool:
    if CMD:
        return True
    try:
        import edge_tts  # noqa: F401
        return True
    except Exception:
        return False


async def _edge(text: str, out: Path) -> bool:
    try:
        import edge_tts
    except Exception:
        return False
    try:
        comm = edge_tts.Communicate(
            text, VOICE, rate=RATE, pitch=PITCH, volume=VOLUME)
        await comm.save(str(out))
        return out.exists() and out.stat().st_size > 0
    except Exception as e:
        logger.warning(f"[TTS] edge-tts 失败: {type(e).__name__}: {e}")
        return False


def _cmd_tts(text: str, out: Path) -> bool:
    try:
        exe = shutil.which(CMD) or CMD
        r = subprocess.run(
            [exe, str(out)], input=str(text).encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIMEOUT)
        if r.returncode != 0:
            logger.warning(
                f"[TTS] LOCAL_TTS_CMD 退出码 {r.returncode}: "
                f"{r.stderr.decode('utf-8', 'ignore')[:200]}")
            return False
        return out.exists() and out.stat().st_size > 0
    except Exception as e:
        logger.warning(f"[TTS] LOCAL_TTS_CMD 失败: {type(e).__name__}: {e}")
        return False


async def synthesize(text: str, out_path: str | None = None) -> str | None:
    """把文字合成为语音文件；失败返回 None（调用方降级云端/文字）。"""
    t = str(text or "").strip()
    if not t:
        return None
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup()
    out = Path(out_path) if out_path else (
        OUT_DIR / f"tts_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp3")

    if CMD:
        ok = await asyncio.to_thread(_cmd_tts, t, out)
    else:
        ok = await _edge(t, out)
    if ok:
        logger.info(f"[TTS] 本地合成完成：{out}（{out.stat().st_size} bytes）")
        return str(out)
    return None


def status_text() -> str:
    if CMD:
        return f"· 本地 TTS：LOCAL_TTS_CMD={CMD}"
    try:
        import edge_tts  # noqa: F401
        return f"· 本地 TTS：edge-tts（{VOICE}）"
    except Exception:
        return "· 本地 TTS：未安装 edge-tts，也没配 LOCAL_TTS_CMD"
