# scripts/probe_mood_chain.py
"""
离线跑一遍心情链路，验证「一句话 → 心理活动 → 心情涨落 → prompt → 主动程度」。

不做网络请求、不碰线上 data：MOOD_FILE / MOOD_HISTORY / MOOD_THINK 全指到临时目录。
用法：python scripts/probe_mood_chain.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

_TMP = Path(tempfile.mkdtemp(prefix="mood_probe_"))
os.environ["MOOD_FILE"] = str(_TMP / "mood.json")
os.environ["MOOD_THINK_FILE"] = str(_TMP / "mood_think.json")
os.environ["MOOD_SCOPE"] = "session"
os.environ["MOOD_UPDATE"] = "v2"
os.environ["MOOD_FROM_JUDGE"] = "true"
os.environ["MOOD_IMPULSE_QUIET_START"] = "0"
os.environ["MOOD_IMPULSE_QUIET_END"] = "0"

from services import mood  # noqa: E402

mood.MOOD_HISTORY = _TMP / "mood_history.jsonl"
mood._SHIFT_CACHE["mtime"] = -1.0
mood._SHIFT_CACHE["rows"] = []

SK = "group_900001"
QQ = "99900001"


def _line(title: str) -> None:
    print("\n" + "=" * 64)
    print(title)
    print("=" * 64)


def observe(impact: int, conf: float, word: str, src: str, mind: str,
            sk: str = SK) -> dict:
    r = mood.observe(sk, impact, confidence=conf, word=word,
                     why=word, src=src, mind=mind, about_qq=QQ)
    m = mood.get_mood(sk)
    print(f"  impact {impact:+d}（conf {conf:.2f}）"
          f" → v={r['v']:+.3f}  dv={r['dv']:+.3f}"
          f"  K={r['K']:.2f}  P={r['P']:.2f}  档={mood.label_for(r['v'])}")
    return r


_line("① 低心情：两句扎心的话（每句 impact -3）")
r1 = observe(-3, 0.85, "被骂了", "群友当众骂她「傻鱼，滚」", "有点懵，也很委屈")
r2 = observe(-3, 0.85, "被否定", "又有人说「你唱得真难听」", "不想再开口了")
cur_v = mood.get_mood(SK)["value"] / 100.0

_line("② 好感：判读只把 dv 和名义步长交给 profiles（不写库）")
try:
    from services import profiles
    _delta = -0.3          # impact=3 的名义步长（MOOD_MAX_DELTA 上限）
    _before = 0.20
    _step = profiles.affinity_v1_step(
        _delta, float(r2["dv"]), _before,
        gain=0.10, trust_speed=1.0, k_eff=float(r2["K"]), novelty=1.0)
    print(f"  名义步长 Δ{_delta:+.2f} + 实际位移 dv{r2['dv']:+.3f}"
          f" → 好感 {_before:+.2f} {_step:+.3f} → {_before + _step:+.2f}")
except Exception as e:
    print(f"  （好感公式离线不可用：{type(e).__name__}: {e}）")

_line("③ 这一轮 prompt 里她看到什么（status_block）")
print(mood.status_block(SK, speaker_qq=QQ) or "（空）")
print("\n--- mood_prompt（正文语气提示）---")
print(mood.mood_prompt(SK) or "（空）")

_line("④ 行为乘数 mood_factors")
for k, v in mood.mood_factors(SK).items():
    if k in ("voice", "sticker", "delay", "chatty", "group"):
        print(f"  {k:8s} {v:.3f}")

_line("⑤ 主动私聊打分（低心情 vs 平静）")
try:
    from services import proactive
    _m = mood.mood_factors(SK)
    _low = proactive.score_math(
        chatty=float(_m["chatty"]), intimacy=0.7, drift=1.0,
        affinity=0.5, mood_v=cur_v, accept=0.0)
    _calm = proactive.score_math(
        chatty=1.0, intimacy=0.7, drift=1.0,
        affinity=0.5, mood_v=0.0, accept=0.0)
    print(f"  现在（心情 {cur_v:+.2f}，chatty {_m['chatty']:.2f}）："
          f"score={_low['score']:.3f}（倾诉加成 ×{_low['pour']}）")
    print(f"  假设平静（心情 +0.00，chatty 1.00）："
          f"score={_calm['score']:.3f}")
    print(f"  门槛 MIN_SCORE={proactive.MIN_SCORE}")
except Exception as e:
    print(f"  （主动私聊打分离线不可用：{type(e).__name__}: {e}）")

_line("⑥ 高心情：另一段对话里有人把她的翻唱发到群里夸（impact +3）")
SK2 = "group_900002"
observe(+3, 0.85, "被夸了", "有人把她的翻唱发到群里夸「唱得真好」", "有点得意",
        sk=SK2)
_m = mood.mood_factors(SK2)
print(f"  chatty={_m['chatty']:.3f}  voice={_m['voice']:.3f} "
      f"sticker={_m['sticker']:.3f}  delay={_m['delay']:.3f}")

_line("⑦ 冲动扫描（mood_impulse；临时状态文件）")
try:
    os.environ["MOOD_IMPULSE"] = "true"
    os.environ["MOOD_IMPULSE_FILE"] = str(_TMP / "impulse.json")
    from services import mood_impulse
    mood_impulse.STATE_FILE = _TMP / "impulse.json"
    imp = mood_impulse.next_impulse()
    print(f"  {imp or '（没有冲动：幅度/水平/冷却未到）'}")
except Exception as e:
    print(f"  （冲动扫描离线不可用：{type(e).__name__}: {e}）")

print("\n完成。全程只读临时目录。")
