import json
import re
import time

now = time.time()
rows = []
for line in open("data/llm_trace/2026-12-03.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if now - float(r.get("ts") or 0) <= 3700:
        rows.append(r)


def bigrams(s):
    s = re.sub(r"\s+", "", str(s or ""))
    return {s[i:i + 2] for i in range(max(0, len(s) - 1))}


def blocks(r):
    out = {}
    for m in r.get("msgs") or []:
        c = str(m.get("content") or "")
        for line in c.splitlines():
            if line.startswith("▍总结｜"):
                out["summary"] = c[c.find(line) + len(line):].split("▍")[0].strip()
            if line.startswith("▍梗百科｜"):
                out["meme"] = c[c.find(line) + len(line):].split("▍")[0].strip()
    return out


def current_text(r):
    for m in reversed(r.get("msgs") or []):
        if m.get("role") == "user":
            return str(m.get("content") or "")
    return ""


def current_line(r):
    t = current_text(r)
    lines = [x.strip() for x in t.splitlines() if x.strip()]
    # 真正的当前消息通常是最后一条 [N] #...，不是后面的【必须回应】说明
    for x in reversed(lines):
        if re.match(r"\[\d+\]\s*#", x):
            return x
    for x in reversed(lines):
        if x.startswith("【") or x.startswith("（"):
            continue
        return x
    return ""


print("traces", len(rows))
flags = []
for r in rows:
    b = blocks(r)
    q = current_line(r)
    sm = b.get("summary") or ""
    rep = str(r.get("reply") or "")
    qb, sb = bigrams(q), bigrams(sm)
    overlap = len(qb & sb) / max(1, len(qb))
    substantive = len(q) >= 10 and not q.startswith("（")
    if sm and substantive and overlap < 0.03:
        flags.append((r.get("time"), r.get("key"), "summary_offtopic",
                      round(overlap, 2), q[:90], sm[:120], rep[:90]))
    if rep.strip().startswith("[[THINK") and rep.strip().endswith("]]"):
        flags.append((r.get("time"), r.get("key"), "think_only", "",
                      q[:90], sm[:80], rep[:90]))
    if "梗百科" in b:
        flags.append((r.get("time"), r.get("key"), "meme", "",
                      q[:90], b.get("meme", "")[:120], rep[:90]))

print("flags", len(flags))
for f in flags:
    print(" | ".join(str(x).replace("\n", " / ") for x in f))
