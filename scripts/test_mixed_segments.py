#!/usr/bin/env python3
# scripts/test_mixed_segments.py
"""男女轮流段的「分段 → 合并 → 判不判对唱」回归测试（2026-12-05）。

用户听感 ①：「bgm 很乱，男女声没分离就去变声」→ 当时日志是
    分段 30 超过上限 24 → 回退单音色 + pitch=0（整首一套女声）。

用户听感 ②（改完再看一次）：「男女混合的结果好像走单音了」，日志：
    [QWEN] 判 female｜全曲 p50=184Hz
    🎭 [MIXED] F0 分段：11 段｜男 5 段/18.5s｜女 6 段/208.7s
       · 41.1-43.1s male p50=79Hz    ← 2.0s
       · 98.3-99.6s male p50=155Hz   ← 1.3s
       · 131.8-132.8s male p50=140Hz ← 1.0s
       · 160.7-172.4s male p50=133Hz ← 11.7s
       · 210.9-213.4s male p50=131Hz ← 2.5s
这些「男声」是同一位女声的低音区 + 八度误判（女声段 p50 304Hz 也是
152Hz 翻了一倍），被 +12 硬抬一个八度 → 一段正常一段跳调。

所以现在加两道闸：
  ① 男声段短于 MIXED_MIN_MALE_SEG_SEC(3s) → 并进邻居按女声处理；
  ② 男声总时长 < max(10s, 全曲 12%) → 整首按单音色（不是对唱）。

用法（容器里跑，需要 ffmpeg）：
    docker cp node.py qq-grok-bot:/app/node.py
    docker exec qq-grok-bot python scripts/test_mixed_segments.py
    docker exec qq-grok-bot rm -f /app/node.py
"""
from __future__ import annotations

import array
import math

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
    """blocks = [(秒, 基频Hz), ...]。

    ⚠️ 故意用**无颤音的稳定音**：`_f0_frames` 是 8k 自相关，对稳定单音几乎分毫不差
    （实测 120Hz → 119.8，300Hz → 300.0）；一旦加 5Hz 颤音，40ms 窗内周期在变，
    自相关峰会散开、八度乱跳 —— 那是 F0 估计器的问题，不是这里要测的分段/合并逻辑。
    所以这个脚本只保证「分段/合并/对唱判定」是确定的，真人声的 F0 质量另说。
    """
    a = array.array("h")
    for dur, f0 in blocks:
        n = int(dur * sr)
        for i in range(n):
            t = i / sr
            v = 0.30 * math.sin(2 * math.pi * f0 * t)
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
    # 前 5 组只测 F0 那条路：关掉「耳朵分段」，免得真去打 Qwen 接口
    node.MIXED_ASR_SEG = False

    print("=" * 68)
    print("  [MIXED] 分段 / 合并 / 判不判对唱")
    print("=" * 68)
    tmp = Path(tempfile.mkdtemp())

    # ---------- ① 真对唱：4s 男 / 4s 女 交替 ×6 ----------
    print("\n[1] 真对唱：4s 男(120Hz) / 4s 女(300Hz) 交替 ×6（48s）")
    p = tmp / "duet.wav"
    blocks = [(4.0, 120.0 if i % 2 == 0 else 300.0) for i in range(12)]
    make_wav(p, blocks)
    segs = node._detect_duet_segments(p)
    male = [r for r in segs if r["gender"] == "male"]
    female = [r for r in segs if r["gender"] == "female"]
    print(f"    段数 {len(segs)}｜男 {len(male)}｜女 {len(female)}")
    ok(f"判成对唱（{len(segs)} 段 ≤ 16）") if segs and len(segs) <= 16 else \
        bad(f"真对唱没判出来：{len(segs)} 段")
    ok("男女都判出来了") if male and female else bad("男女没都判出来")

    # ---------- ② 上限压到 8 → 合并，不是回退 ----------
    print("\n[2] 上限压到 8 段（模拟真机 30 > 24 的场景）")
    _old = node.MIXED_MAX_SEGMENTS
    node.MIXED_MAX_SEGMENTS = 8
    try:
        segs4 = node._detect_duet_segments(p)
    finally:
        node.MIXED_MAX_SEGMENTS = _old
    print(f"    合并后 {len(segs4)} 段")
    ok(f"合并到上限（{len(segs4)} == 8）") if len(segs4) == 8 else \
        bad(f"没合并到上限：{len(segs4)} 段（0 = 又回退单音色了）")
    ok("合并后仍覆盖整首") if segs4 and abs(segs4[-1]["end"]
                                        - segs4[0]["start"] - 48.0) < 1.5 else \
        bad("合并后时间轴断了")

    # ---------- ③ 单一女声 ----------
    print("\n[3] 单一女声 24s（不该判成对唱）")
    p2 = tmp / "solo.wav"
    make_wav(p2, [(24.0, 300.0)])
    segs2 = node._detect_duet_segments(p2)
    print(f"    段数 {len(segs2)}")
    ok("没误判成对唱") if not segs2 else bad(f"单一女声被判成 {len(segs2)} 段对唱")

    # ---------- ④ 真机场景：女声主体 + 1.5s 低音下沉 ----------
    print("\n[4] 女声主体 + 每 8s 掉 1.5s 到 130Hz（= 真机 rvc_..._80 的形状）")
    p3 = tmp / "dips.wav"
    blk = []
    for _ in range(6):
        blk.append((8.0, 300.0))
        blk.append((1.5, 130.0))
    make_wav(p3, blk)
    segs3 = node._detect_duet_segments(p3)
    print(f"    段数 {len(segs3)}")
    ok("短男声被并掉 → 按单音色") if not segs3 else \
        bad(f"1.5s 的假男声还是被判成对唱：{len(segs3)} 段")

    # ---------- ⑤ 有长男声段但占比太低 ----------
    print("\n[5] 女 28s + 男 4s + 女 28s（男声占 6.7%，不是对唱）")
    p4 = tmp / "one_male.wav"
    make_wav(p4, [(28.0, 300.0), (4.0, 120.0), (28.0, 300.0)])
    segs5 = node._detect_duet_segments(p4)
    print(f"    段数 {len(segs5)}")
    ok("占比不足 → 按单音色") if not segs5 else \
        bad(f"占比 6.7% 还是被判成对唱：{len(segs5)} 段")

    # ---------- ⑥ 耳朵分段：Qwen 说谁在唱就按谁分 ----------
    print("\n[6] Qwen-Audio 分段（打桩：15s 窗，男/女/男/女）")
    _calls = {"n": 0}

    def _fake_b64(path, start, dur, bitrate="32k"):
        return f"{start:.1f}"

    def _fake_text(b64, prompt):
        i = int(float(b64) // 15)
        return '{"gender":"male"}' if i % 2 == 0 else '{"gender":"female"}'

    _old_seg, _old_b64, _old_txt = (node.MIXED_ASR_SEG, node._audio_b64_window,
                                    node._qwen_audio_text)
    node.MIXED_ASR_SEG = True
    node.DASHSCOPE_API_KEY = "test"
    node._audio_b64_window = _fake_b64
    node._qwen_audio_text = _fake_text
    try:
        p5 = tmp / "ear.wav"
        make_wav(p5, [(15.0, 120.0), (15.0, 300.0), (15.0, 120.0), (15.0, 300.0)])
        segs6 = node._detect_duet_segments(p5)
    finally:
        node.MIXED_ASR_SEG, node._audio_b64_window, node._qwen_audio_text = (
            _old_seg, _old_b64, _old_txt)
    print(f"    段数 {len(segs6)}")
    ok(f"按耳朵分成 4 段：{[(round(r['start']), r['gender']) for r in segs6]}") \
        if len(segs6) == 4 else bad(f"耳朵分段结果不对：{len(segs6)} 段")
    ok("男女交替正确") if [r["gender"] for r in segs6] == [
        "male", "female", "male", "female"] else bad("性别标签顺序不对")

    # ---------- ⑦ 男声段逐段兜底（真机 276/309/152Hz 那一组） ----------
    print("\n[7] 男声段逐段判：median 被八度误判拉高，低音段要再抬八度")
    _fake_segs = [
        {"start": 0.0, "end": 14.0, "gender": "female",
         "p10": 300, "p50": 310, "p90": 320},
        {"start": 14.0, "end": 28.0, "gender": "male",
         "p10": 260, "p50": 276, "p90": 290},
        {"start": 28.0, "end": 128.0, "gender": "female",
         "p10": 300, "p50": 308, "p90": 320},
        {"start": 128.0, "end": 142.0, "gender": "male",
         "p10": 295, "p50": 309, "p90": 320},
        {"start": 156.0, "end": 170.0, "gender": "male",
         "p10": 145, "p50": 152, "p90": 160},
    ]
    _old_det = node._detect_duet_segments
    node._detect_duet_segments = lambda p: [dict(x) for x in _fake_segs]
    try:
        plan = node._plan_mixed_cover("dummy.wav")
    finally:
        node._detect_duet_segments = _old_det
    got = [r["pitch"] for r in (plan.get("segments") or [])]
    print(f"    pitch = {got}")
    ok("低音男声段（152Hz）再抬一个八度") if len(got) == 5 and got[4] == 12 else \
        bad(f"152Hz 那段没抬八度：{got}")
    ok("已在女声区的男声段保持 +0") if got[:4] == [0, 0, 0, 0] else \
        bad(f"高音段被乱抬：{got}")

    # ---------- ⑧ 拆轨：男女各成一条互补音轨，再拼回去 ----------
    print("\n[8] 拆轨：男 0-10s / 女 10-20s / 男 20-30s")
    p6 = tmp / "split_src.wav"
    make_wav(p6, [(10.0, 120.0), (10.0, 300.0), (10.0, 120.0)])
    _segs = [
        {"start": 0.0, "end": 10.0, "gender": "male", "p10": 115, "p50": 120, "p90": 125},
        {"start": 10.0, "end": 20.0, "gender": "female", "p10": 295, "p50": 300, "p90": 305},
        {"start": 20.0, "end": 30.0, "gender": "male", "p10": 115, "p50": 120, "p90": 125},
    ]
    f_in = tmp / "f_in.wav"
    m_in = tmp / "m_in.wav"
    ok1 = node._mask_wav(p6, f_in, _segs, ("male",), "女声轨")
    ok2 = node._mask_wav(p6, m_in, _segs, ("female",), "男声轨")
    ok("两条轨都生成") if ok1 and ok2 else bad("_mask_wav 失败")

    def _rms(path, t0, dur=3.0):
        with wave.open(str(path), "rb") as w:
            ch, sw, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
            n0 = int(t0 * sr)
            w.setpos(n0)
            raw = w.readframes(int(dur * sr))
        a = array.array("h")
        a.frombytes(raw)
        if not a:
            return 0.0
        return (sum(x * x for x in a[::7]) / max(1, len(a[::7]))) ** 0.5

    _f_male_zone, _f_female_zone = _rms(f_in, 2.0), _rms(f_in, 12.0)
    _m_male_zone, _m_female_zone = _rms(m_in, 2.0), _rms(m_in, 12.0)
    print(f"    女声轨：男声区 rms={_f_male_zone:.0f}｜女声区 rms={_f_female_zone:.0f}")
    print(f"    男声轨：男声区 rms={_m_male_zone:.0f}｜女声区 rms={_m_female_zone:.0f}")
    ok("女声轨里男声段被静音") if _f_male_zone < _f_female_zone * 0.2 else \
        bad(f"女声轨没静音男声段：{_f_male_zone:.0f} vs {_f_female_zone:.0f}")
    ok("男声轨里女声段被静音") if _m_female_zone < _m_male_zone * 0.2 else \
        bad(f"男声轨没静音女声段：{_m_female_zone:.0f} vs {_m_male_zone:.0f}")

    # 两条拼回去：时间互补 → 相加后整首都有声
    merged = tmp / "merged.wav"
    _ok = node._sum_files([f_in, m_in], merged, label="男女声")
    ok("拼回一条") if _ok and merged.exists() else bad("_sum_files 失败")
    if _ok and merged.exists():
        _a, _b = _rms(merged, 2.0), _rms(merged, 12.0)
        print(f"    拼回后：男声区 rms={_a:.0f}｜女声区 rms={_b:.0f}")
        ok("拼回后两段都有声") if _a > 100 and _b > 100 else \
            bad(f"拼回后有静音段：{_a:.0f} / {_b:.0f}")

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
