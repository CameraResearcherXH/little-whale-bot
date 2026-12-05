#!/usr/bin/env python3
# scripts/test_mixed_segments.py
"""男女轮流段的「分段 → 合并」回归测试（2026-12-05）。

用户听感：「bgm 很乱，感觉男女声并没有很好的音声分离就去变声」。
真机日志：

    🎭 [MIXED] F0 分段：30 段｜男 15 段/86.8s｜女 15 段/140.4s
    🎭 [MIXED] 分段 30 超过上限 24 → 回退单音色（避免 RVC 调用过多）
    🎛️ RVC pitch=0

即：段数超限就**整首回退成一套音色**，男声段等于没变；而且
`process_rvc_task` 还把 `with_inst` 硬写成 True，纯人声的「复读」
会被 Demucs 榨出一轨伪伴奏当 BGM 混回去 → 用户听到的「BGM 很乱」。

这个脚本用合成音频（120Hz 男 / 300Hz 女 交替）验证：
  ① 平滑后段数不再虚高；
  ② 超过上限时是**合并**到上限，而不是回退成空；
  ③ 单一声部仍然不误判成对唱。

用法（容器里跑，需要 ffmpeg）：
    docker cp node.py qq-grok-bot:/app/node.py
    docker exec qq-grok-bot python scripts/test_mixed_segments.py
    docker exec qq-grok-bot rm -f /app/node.py
"""
from __future__ import annotations

import array
import math
import random
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_fails: list = []


def ok(msg: str) -> None:
    print(f"  ✅ {msg}")


def bad(msg: str) -> None:
    _fails.append(msg)
    print(f"  ❌ {msg}")


def make_wav(path: Path, blocks, sr: int = 8000) -> None:
    """blocks = [(秒, 基频Hz), ...]，带一点颤音 + 噪声，模拟真人。"""
    a = array.array("h")
    rnd = random.Random(7)
    for dur, f0 in blocks:
        n = int(dur * sr)
        for i in range(n):
            t = i / sr
            vib = 1.0 + 0.02 * math.sin(2 * math.pi * 5.0 * t)
            v = 0.30 * math.sin(2 * math.pi * f0 * vib * t)
            v += 0.02 * (rnd.random() * 2 - 1)
            a.append(int(max(-1.0, min(1.0, v)) * 32767))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(a.tobytes())


def main() -> int:
    import node

    # node.py 是给 Windows 算力机写的：subprocess 带 creationflags，
    # 在 Linux 上会 ValueError。测试里换成 0（= 不加标志）。
    node.CREATE_NO_WINDOW = 0

    print("=" * 68)
    print("  [MIXED] 分段 / 合并")
    print("=" * 68)
    tmp = Path(tempfile.mkdtemp())

    # ---------- ① 12 段对唱（男 120Hz / 女 300Hz 各 2s 交替，共 24s） ----------
    print("\n[1] 合成对唱：12 个 2s 段交替")
    p = tmp / "duet.wav"
    blocks = [(2.0, 120.0 if i % 2 == 0 else 300.0) for i in range(12)]
    make_wav(p, blocks)
    segs = node._detect_duet_segments(p)
    male = [r for r in segs if r["gender"] == "male"]
    female = [r for r in segs if r["gender"] == "female"]
    print(f"    段数 {len(segs)}｜男 {len(male)}｜女 {len(female)}")
    for r in segs[:14]:
        print(f"      · {r['start']:5.1f}-{r['end']:5.1f}s {r['gender']:<6} "
              f"p50={r['p50']:.0f}Hz")
    ok(f"段数没虚高（{len(segs)} ≤ 16）") if len(segs) <= 16 else \
        bad(f"段数还是太多：{len(segs)}")
    ok("男女都判出来了") if male and female else bad("男女没都判出来")

    # ---------- ② 上限压到 4 → 合并，不是回退 ----------
    print("\n[2] 上限压到 4 段（模拟真机 30 > 24 的场景）")
    _old = node.MIXED_MAX_SEGMENTS
    node.MIXED_MAX_SEGMENTS = 4
    try:
        segs4 = node._detect_duet_segments(p)
    finally:
        node.MIXED_MAX_SEGMENTS = _old
    print(f"    合并后 {len(segs4)} 段")
    ok(f"合并到上限（{len(segs4)} == 4）") if len(segs4) == 4 else \
        bad(f"没合并到上限：{len(segs4)} 段（0 = 又回退单音色了）")
    ok("合并后仍覆盖整首") if segs4 and abs(segs4[-1]["end"]
                                        - segs4[0]["start"] - 24.0) < 1.0 else \
        bad("合并后时间轴断了")

    # ---------- ③ 单一声部不该判成对唱 ----------
    print("\n[3] 单一女声 24s（不该判成对唱）")
    p2 = tmp / "solo.wav"
    make_wav(p2, [(24.0, 300.0)])
    segs2 = node._detect_duet_segments(p2)
    print(f"    段数 {len(segs2)}")
    ok("没误判成对唱") if not segs2 else bad(f"单一女声被判成 {len(segs2)} 段对唱")

    print("\n" + "=" * 68)
    if _fails:
        print(f"  ❌ {len(_fails)} 项未通过")
        for f in _fails:
            print("    ·", f)
        return 1
    print("  ✅ 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
