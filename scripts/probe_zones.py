#!/usr/bin/env python3
"""记忆区 / 档案区验收探针（2026-11-30）。

不连模型、不发消息、不碰线上数据：在 data/_probe_zones 下造一个临时
memory.db 和一组 profiles，验证：
  A. 记忆区：时间窗 / 情感阈值（valence）/ 近义词扩展 / 时段标签 / 好感清洗
  B. 档案区：独立索引、好感阈值、目录/详情两层
  C. 注册表：profile_search 能被工具 RAG 动态挂上
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORK = ROOT / "data" / "_probe_zones"
shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True, exist_ok=True)
os.environ["MEMORY_BACKEND"] = "sqlite"
os.environ["MEMORY_DB"] = str(WORK / "memory.db")

try:  # 本地开发机没装 nonebot，只跑记忆/档案区逻辑；工具注册表在容器里验
    import nonebot

    nonebot.init()
except ModuleNotFoundError:
    nonebot = None

from services import (memdb, memory_v2, profiles, profile_zone, rag_labels,
                      segments, tool_index)

try:
    from services import reply_pipeline
except Exception:      # 本地可能缺依赖；背景补位逻辑在容器里也要验
    reply_pipeline = None

FAILS: list = []


def check(name, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" → {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def _at(days_ago: float, hh: int = 10) -> float:
    t = time.localtime(time.time() - days_ago * 86400)
    base = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, 0, 0, 0, 0, -1))
    return base


def seed_memories() -> dict:
    ids = {}
    ids["hotpot"] = memdb.remember(
        text="和小明去吃火锅，他开心得不行", about_qq="111", gid="G1",
        valence=0.6, delta=0.4, salience=0.7, mood_word="开心", importance=0.6)
    ids["fight"] = memdb.remember(
        text="和小红吵架了，很难过", about_qq="222", gid="G1",
        valence=-0.6, delta=-0.3, salience=0.7, mood_word="难过", importance=0.6)
    ids["work"] = memdb.remember(
        text="下载了一份年度报告", about_qq="333", gid="G1",
        valence=0.0, delta=0.0, salience=0.1, importance=0.3)
    # 时间：火锅=昨天上午，吵架=前天晚上，报告=今天
    c = memdb._conn()
    c.execute("UPDATE memories SET ts=? WHERE id=?", (_at(1, 10), ids["hotpot"]))
    c.execute("UPDATE memories SET ts=? WHERE id=?", (_at(2, 21), ids["fight"]))
    c.execute("UPDATE memories SET ts=? WHERE id=?", (_at(0, 9), ids["work"]))
    c.commit()
    # 干扰项：今天一堆无关记忆，用来验证近义词扩展不是靠「最近 N 条」蒙对
    for i in range(8):
        memdb.remember(text=f"今天群里在聊游戏第{i}集", about_qq="444",
                       gid="G1", valence=0.0, salience=0.1, importance=0.3)
    memdb.backfill_daypart()
    return ids


def seed_profiles() -> None:
    d = WORK / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    profiles.PROFILE_DIR = d
    profile_zone.refresh()

    def prof(qq, name, **kw):
        p = {"qq": qq, "nickname": name,
             "aliases": kw.pop("aliases", []), "affinity": kw.pop("affinity", 0.0)}
        p.update(kw)
        (d / f"{qq}_profile.json").write_text(
            json.dumps(p, ensure_ascii=False), encoding="utf-8")

    prof("111", "小明", aliases=["明明"], affinity=0.72,
         personality="程序员，喜欢猫，怕辣",
         long_term_impression="话不多但靠谱",
         groups={"G1": {"call_name": "小明", "role": "群友", "note": "常在深夜出没"}})
    prof("222", "小红", affinity=-0.35,
         personality="爱追剧，讨厌加班",
         long_term_impression="情绪来得快去得也快")
    prof("333", "老王", affinity=0.18,
         personality="喜欢猫和咖啡，爱抬杠",
         long_term_impression="嘴硬心软")
    (d / "111_bond.json").write_text(json.dumps(
        {"bond_word": "闷葫芦", "notes": [{"text": "他不太爱说话，别逼他"}]},
        ensure_ascii=False), encoding="utf-8")


def main() -> int:
    ids = seed_memories()
    seed_profiles()

    # ---- A. 记忆区 ----
    hits = memory_v2.recall("火锅", limit=5, gid="G1")
    check("记忆区：关键词命中", any(h["id"] == ids["hotpot"] for h in hits),
          f"{len(hits)} 条")

    y0 = _at(1, 0)
    y1 = _at(0, 0)
    hits = memory_v2.recall("昨天", limit=8, gid="G1")
    check("记忆区：时间窗是过滤（只回昨天）",
          bool(hits) and all(y0 <= h["created_at"] < y1 for h in hits),
          f"{len(hits)} 条")

    hits = memory_v2.recall("开心的事", limit=8, gid="G1")
    check("记忆区：情感阈值 valence>=0.2",
          any(h["id"] == ids["hotpot"] for h in hits)
          and not any(h["id"] == ids["fight"] for h in hits),
          f"{len(hits)} 条")

    hits = memory_v2.recall("高兴", limit=3, gid="G1")
    check("记忆区：近义词扩展（高兴→开心）",
          bool(hits) and hits[0]["id"] == ids["hotpot"],
          f"top={hits[0]['summary'][:20] if hits else '—'}")

    hits = memory_v2.recall("火锅", limit=5, affinity_min=0.5)
    check("记忆区：好感阈值 affinity>=0.5",
          any(h["id"] == ids["hotpot"] for h in hits), f"{len(hits)} 条")
    hits = memory_v2.recall("吵架", limit=5, affinity_max=-0.2)
    check("记忆区：好感阈值 affinity<=-0.2",
          hits and all(h["about_qq"] == "222" for h in hits), f"{len(hits)} 条")

    tags = memdb.tags_for(text="深夜的事", ts=_at(1, 23))
    check("记忆区：时段标签 daypart=深夜",
          ("daypart", "深夜", 0.6) in tags)

    tr = memory_v2.parse_time_expression("昨天")
    cat = memory_v2.recall_catalog("火锅", time_range=tr, gid="G1")
    check("记忆区：目录（时间+关键词）只回昨天那批",
          cat["total"] >= 1 and all(x["id"] == ids["hotpot"] for x in cat["items"]),
          f"total={cat['total']}")

    # ---- B. 档案区 ----
    items = profile_zone.search("喜欢猫")
    qqs = {x["qq"] for x in items}
    check("档案区：按内容检索（喜欢猫）", {"111", "333"} <= qqs and "222" not in qqs,
          str(sorted(qqs)))
    items = profile_zone.search("喜欢猫", affinity_min=0.5)
    check("档案区：好感阈值过滤", [x["qq"] for x in items] == ["111"],
          str([x["qq"] for x in items]))
    cat = profile_zone.catalog()
    check("档案区：目录按好感排序", cat and cat[0]["qq"] == "111", cat[0]["summary"] if cat else "")
    d = profile_zone.detail("111", gid="G1")
    check("档案区：详情含性格/备注/相处",
          "猫" in d.get("personality", "") and d.get("notes") and d.get("call_name") == "小明",
          d.get("stage", ""))
    check("档案区：与记忆区分开（不读 memdb）",
          all(not str(x["qq"]).startswith("mem") for x in profile_zone.catalog()))

    # ---- B2. 段压缩 → 旧背景补位 ----
    segments.add_processed("seg_probe", "整段原文…", mood="开心", value=0.4,
                           brief="火锅 她回：好吃")
    segments.add_processed("seg_probe", "没有压缩的旧段")
    rows = segments.recent_processed("seg_probe", 1)
    check("段压缩：brief 落库", rows and rows[0].get("brief") == "",
          "旧调用不带 brief 也不报错")
    rows = segments.recent_processed("seg_probe", 2)
    check("段压缩：brief 可回读", rows[0].get("brief") == "火锅 她回：好吃",
          rows[0].get("brief", ""))

    hits = memory_v2.recall("火锅", limit=2, mark_hit=False)
    if reply_pipeline is not None:
        _pid = hits[0]["id"] if hits else ""
        _primary = [hits[0]] if hits else []
        _extra = ([{"id": _pid}] if _pid else []) + [{"id": "bg2"}, {"id": "bg3"}]
        out = reply_pipeline.merge_background(_primary, _extra, cap=2)
        ids = [x["id"] for x in out]
        n0 = len(_primary)
        check("背景补位：主路在前、去重、最多补 2 条",
              len(ids) == len(set(ids)) and len(ids) <= n0 + 2
              and (not _pid or ids[0] == _pid), str(ids))
        check("背景补位：补进来的都标 bg",
              all(x.get("bg") for x in out[n0:]) and len(out) - n0 == 2)
        _p = [{"id": "a"}, {"id": "b"}]
        check("背景补位：主路够数不补",
              reply_pipeline.merge_background(_p, [{"id": "c"}]) == _p)
    else:
        print("[SKIP] 背景补位：reply_pipeline 导入失败")

    # ---- C. 工具 RAG（需要 nonebot；本地跳过）----
    if nonebot is None:
        print("[SKIP] 注册表：本地无 nonebot，容器里验")
    else:
        from plugins import chat  # noqa: F401  注册内置工具
        from services import llm
        llm.set_availability(lambda name: (True, ""))
        names = [(s.get("function") or {}).get("name")
                 for s in llm.tools_for("private_1", "查一下谁的档案，谁跟我关系最好")]
        check("注册表：profile_search 被工具 RAG 挂上", "profile_search" in names,
              str(names))

    print("\nZONE_PROBE_FAILS", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
