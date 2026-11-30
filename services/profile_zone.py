# services/profile_zone.py
"""好感 / 档案区：独立于记忆区的一份「人」检索索引（2026-11-30）。

用户原话：
  「我们的好感和记忆要分出来，两个构建，现在我们 RAG 已经有图书馆区、好感区、
    记忆区和工具区……记忆目录和详细机制也可以纳入，目录方便查询后内容概括，
    详细内容方便检索到内容。」

分工：
  · 记忆区（memdb + FTS5）= 发生过什么（事件、对话、detail）；
  · 档案区（本模块）        = 这个人是谁、关系怎样、相处经验（印象/身份/
    性格/场景/bond 注记/好感阶段），数据源是 data/profiles/*.json；
  · 工具区（tool_index）、图书馆区（算力机 RAG）各自独立。

检索：
  · 切词复用 tool_index.words（ASCII 词 + 中文二元组），IDF 按档案语料自己算；
  · 近义词扩展走 rag_labels（和记忆区同一套心情簇）；
  · 清洗维度：好感阈值（affinity_min/max）、群标签（gid 参与过 → 置顶、
    只在本群出现的人优先），都不是加分而是过滤/排序。

目录 / 详情两层：
  · catalog() 只回「名字 + 好感阶段 + 一句印象」，给模型快速定位；
  · detail(qq) 再展开身份/性格/场景/bond 注记。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import profiles as _pf
from . import rag_labels
from . import tool_index as _ti

_LOCK = threading.Lock()
_CACHE = {"fp": None, "docs": []}


def _dir() -> Path:
    return Path(getattr(_pf, "PROFILE_DIR", Path("data/profiles")))


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def stage_of(a: float) -> str:
    """好感阶段名（门槛和 profiles.AFF_TIERS 一致，只取名字）。"""
    try:
        v = float(a or 0.0)
    except Exception:
        v = 0.0
    name = ""
    for th, label, _need in _pf.AFF_TIERS:
        if v >= th:
            name = label
        else:
            break
    if v < 0:
        return "疏远"
    return name or "陌生"


def _doc_text(p: dict, b: dict, gid_out: dict) -> str:
    parts = [
        str(p.get("nickname") or ""), str(p.get("name") or ""),
        " ".join(str(x) for x in (p.get("aliases") or [])),
        str(p.get("call_name") or ""), str(p.get("bond_word") or ""),
        str(p.get("long_term_impression") or ""), str(p.get("identity") or ""),
        str(p.get("personality") or ""), str(p.get("scenario") or ""),
        str(p.get("depth_note") or ""),
        " ".join(str(x) for x in (p.get("topics") or [])),
    ]
    for g in (p.get("groups") or {}).values():
        if isinstance(g, dict):
            parts += [str(g.get("call_name") or ""), str(g.get("role") or ""),
                      str(g.get("identity") or ""), str(g.get("note") or ""),
                      str(g.get("scenario") or "")]
    for n in (b.get("notes") or []):
        if isinstance(n, dict):
            parts.append(str(n.get("text") or ""))
        elif isinstance(n, str):
            parts.append(n)
    gid_out.update({str(k): True for k in (p.get("groups") or {})})
    return " ".join(x for x in parts if x).strip()[:1600]


def _build() -> list:
    """扫 data/profiles，构建档案文档（指纹 = 文件名 + mtime + size）。"""
    d = _dir()
    files = sorted(d.glob("*_profile.json")) if d.exists() else []
    fp = []
    docs = []
    now = time.time()
    for f in files:
        try:
            st = f.stat()
        except Exception:
            continue
        qq = f.name[: -len("_profile.json")]
        bf = d / f"{qq}_bond.json"
        try:
            bst = bf.stat()
            bmt = bst.st_mtime_ns
        except Exception:
            bmt = 0
        fp.append((qq, st.st_mtime_ns, st.st_size, bmt))
        p = _read(f)
        b = _read(bf) if bmt else {}
        groups = {}
        text = _doc_text(p, b, groups)
        aff = float(p.get("affinity") or 0.0)
        name = str(p.get("nickname") or p.get("name") or qq)
        imp = str(p.get("long_term_impression") or "").strip()
        docs.append({
            "qq": qq, "name": name, "text": text,
            "words": _ti.words(text),
            "affinity": aff, "stage": stage_of(aff),
            "groups": groups,
            "summary": f"{name}（{stage_of(aff)}）" + (f"｜{imp[:40]}" if imp else ""),
            "mtime": max(st.st_mtime, bmt / 1e9 if bmt else 0),
            "profile": p, "bond": b,
        })
    # IDF 按本区语料算，不与记忆/工具共用词表
    import math
    df = {}
    for doc in docs:
        for w in doc["words"]:
            df[w] = df.get(w, 0) + 1
    n = max(1, len(docs))
    idf = {w: math.log(1.0 + n / c) for w, c in df.items()}
    for doc in docs:
        doc["_idf"] = idf
    return docs


def _ensure() -> list:
    d = _dir()
    try:
        fp = []
        for p in sorted(d.glob("*_profile.json")):
            st = p.stat()
            bf = d / f"{p.name[: -len('_profile.json')]}_bond.json"
            try:
                bst = bf.stat()
                fp.append((p.name, st.st_mtime_ns, st.st_size,
                           bst.st_mtime_ns, bst.st_size))
            except Exception:
                fp.append((p.name, st.st_mtime_ns, st.st_size, 0, 0))
        fp = tuple(fp)
    except Exception:
        fp = None
    with _LOCK:
        if _CACHE["fp"] == fp:
            return _CACHE["docs"]
        docs = _build()
        _CACHE["fp"] = fp
        _CACHE["docs"] = docs
        return docs


def refresh() -> int:
    """强制重建（写档案后调用；不调用也会按指纹自动发现变化）。"""
    with _LOCK:
        _CACHE["fp"] = None
    return len(_ensure())


def search(query: str, *, gid: str = "", affinity_min=None, affinity_max=None,
           top: int = 5, expand: bool = True) -> list:
    """档案区检索：词面 IDF + 名字命中；好感阈值/群标签清洗后按分排序。"""
    q = str(query or "").strip().lower()
    qw = _ti.words(q) if q else set()
    if expand and qw:
        qw = qw | rag_labels.expand_terms(qw)
    docs = _ensure()
    if not docs:
        return []
    _amin = None if affinity_min is None else float(affinity_min)
    _amax = None if affinity_max is None else float(affinity_max)
    out = []
    for d in docs:
        a = float(d.get("affinity") or 0.0)
        if _amin is not None and a < _amin:
            continue
        if _amax is not None and a > _amax:
            continue
        sc = 0.0
        if qw:
            _idf = d["_idf"]
            sc += sum(_idf.get(w, 0.0) for w in (qw & d["words"]))
            for nm in [d["name"]] + [
                    str(x) for x in (d["profile"].get("aliases") or [])]:
                if nm and len(nm) >= 2 and nm.lower() in q:
                    sc += 3.0
            bw = str(d["profile"].get("bond_word") or "")
            if bw and bw in q:
                sc += 2.0
        if not q and not qw:
            sc = 0.01          # 空查询 = 目录模式，按好感排
        if gid and gid in d["groups"]:
            sc += 0.5          # 同群见过的人优先，但不是硬过滤
        if sc <= 0:
            continue
        out.append({"qq": d["qq"], "name": d["name"], "score": round(sc, 3),
                    "affinity": a, "stage": d["stage"],
                    "summary": d["summary"]})
    out.sort(key=lambda x: (-x["score"], -x["affinity"]))
    return out[:max(1, int(top))]


def catalog(*, gid: str = "", limit: int = 10) -> list:
    """档案目录：按好感从高到低，只回一句概括（给模型先定位）。"""
    docs = sorted(_ensure(), key=lambda d: -float(d.get("affinity") or 0.0))
    if gid:
        docs = ([d for d in docs if gid in d["groups"]] +
                [d for d in docs if gid not in d["groups"]])
    return [{"qq": d["qq"], "name": d["name"], "stage": d["stage"],
             "affinity": float(d["affinity"] or 0.0),
             "summary": d["summary"]} for d in docs[:max(1, int(limit))]]


def detail(qq: str, *, gid: str = "", notes: int = 5) -> dict:
    """展开一位的档案详情（详情层；bond 注记最多 notes 条）。"""
    qq = str(qq or "").strip()
    if not qq:
        return {}
    p = _pf.get_profile(qq)
    if not p:
        return {}
    b = _pf.get_bond(qq)
    g = (p.get("groups") or {}).get(str(gid)) if gid else None
    ns = []
    for n in (b.get("notes") or [])[:max(0, int(notes))]:
        if isinstance(n, dict):
            ns.append(str(n.get("text") or ""))
        elif isinstance(n, str):
            ns.append(n)
    aff = float(p.get("affinity") or 0.0)
    return {
        "qq": qq,
        "name": str(p.get("nickname") or p.get("name") or qq),
        "aliases": [str(x) for x in (p.get("aliases") or [])],
        "call_name": str((g or {}).get("call_name") or p.get("call_name") or ""),
        "stage": stage_of(aff), "affinity": aff,
        "bond_word": str(p.get("bond_word") or ""),
        "impression": str(p.get("long_term_impression") or ""),
        "identity": str(p.get("identity") or ""),
        "personality": str(p.get("personality") or ""),
        "scenario": str((g or {}).get("scenario") or p.get("scenario") or ""),
        "depth_note": str(p.get("depth_note") or ""),
        "topic": str((g or {}).get("note") or ""),
        "notes": [x for x in ns if x],
        "seen_at": float(p.get("last_seen_at") or 0.0),
    }


def render(items, limit: int = 5) -> str:
    """检索结果 → 一行一条（给工具回灌用，别展开成卡片）。"""
    if not items:
        return ""
    return "\n".join(
        f"{i}. {it['name']}（{it['stage']}）｜{it['summary']}"
        for i, it in enumerate((items or [])[:max(1, int(limit))], 1))
