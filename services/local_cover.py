# services/local_cover.py
"""本地翻唱（没有算力机 / `NODE_COVER=0` 时的兜底）。

翻唱不是纯 Python 能一行装好的：要 Demucs 分离 + RVC 变声 + 混音。
所以这里不硬塞一套依赖，而是给你一个**标准外挂命令**：

    LOCAL_COVER_CMD=/opt/cover/run_cover.sh

调用约定（脚本自己实现 Demucs/RVC/ffmpeg）：
    run_cover.sh <输入音频> <输出文件>
  环境变量（只读）：
    COVER_TITLE=歌名
    COVER_GENDER=female|male|""
    COVER_PITCH=半音数（可能为空）
    COVER_WITH_INST=1|0       1=要伴奏，0=清唱
    COVER_SAMPLE_RATE=44100

脚本成功时把成品写到 <输出文件>（mp3/wav/flac 都行），退出码 0。
失败时退出码非 0，stderr 会被截取给用户看。

仓库里给了两个参考实现：
  scripts/local_cover_demucs_rvc.sh    （Linux，Demucs + RVC）
  scripts/local_cover_demucs_rvc.bat   （Windows）
没装 RVC 时它们会明确报「只做了人声分离」，不会假装唱好了。

配置：
  LOCAL_COVER_CMD=            外挂命令（留空 = 本地翻唱不可用）
  LOCAL_COVER_TIMEOUT=1800
  LOCAL_COVER_DIR=data/temp_cover
"""
from __future__ import annotations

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

CMD = (os.getenv("LOCAL_COVER_CMD", "") or "").strip()
TIMEOUT = max(60.0, float(os.getenv("LOCAL_COVER_TIMEOUT", "1800") or 1800))
OUT_DIR = Path(os.getenv("LOCAL_COVER_DIR", "data/temp_cover"))


def enabled() -> bool:
    return bool(CMD)


def run(audio_path: str, *, title: str = "", gender: str = "",
        pitch=None, with_inst: bool = True) -> dict:
    """同步执行本地翻唱命令。返回 {ok, path, error}。"""
    if not CMD:
        return {"ok": False, "path": "", "error": "没配 LOCAL_COVER_CMD（本地翻唱不可用）"}
    src = Path(str(audio_path or ""))
    if not src.exists():
        return {"ok": False, "path": "", "error": f"输入音频不存在：{src}"}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"cover_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp3"
    env = dict(os.environ)
    env.update({
        "COVER_TITLE": str(title or ""),
        "COVER_GENDER": str(gender or ""),
        "COVER_PITCH": "" if pitch is None else str(pitch),
        "COVER_WITH_INST": "1" if with_inst else "0",
        "COVER_SAMPLE_RATE": os.getenv("LOCAL_COVER_SAMPLE_RATE", "44100"),
    })
    exe = shutil.which(CMD) or CMD
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            [exe, str(src), str(out)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"ok": False, "path": "", "error": f"本地翻唱超时（>{int(TIMEOUT)}s）"}
    except Exception as e:
        return {"ok": False, "path": "", "error": f"本地翻唱启动失败：{type(e).__name__}: {e}"}

    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "ignore").strip()[-600:]
        logger.warning(f"[COVER] 本地命令退出码 {r.returncode}: {err}")
        return {"ok": False, "path": "", "error": err or f"退出码 {r.returncode}"}
    if not out.exists() or out.stat().st_size < 1024:
        err = r.stderr.decode("utf-8", "ignore").strip()[-400:]
        return {"ok": False, "path": "", "error": f"命令没产出有效文件。{err}"}

    logger.info(f"[COVER] 本地翻唱完成：{out}（{out.stat().st_size // 1024} KB，"
                f"{time.monotonic() - t0:.1f}s）")
    return {"ok": True, "path": str(out), "error": ""}


def status_text() -> str:
    if not CMD:
        return "· 本地翻唱：未配置（LOCAL_COVER_CMD 为空）"
    return f"· 本地翻唱：{CMD}"
