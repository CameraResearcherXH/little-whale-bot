#!/usr/bin/env python3
# scripts/recommend_model.py
"""按本机硬件推荐本地小模型，不固定 Qwen 2.5 7B。

用法：
    python3 scripts/recommend_model.py
    python3 scripts/recommend_model.py --json
    python3 scripts/recommend_model.py --write-env
    python3 scripts/recommend_model.py --model qwen2.5:3b

推荐原则：
  · 子 agent 只做意图/摘要/压缩，小模型就够；
  · 显存 >=8G 才建议 7B；4~7G 用 3B；纯 CPU 16G 用 3B；8G 内存用 1.5B；
  · 都不够就不建议本地模型，子 agent 走云端或 node。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services import hardware  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-env", action="store_true")
    ap.add_argument("--env-file", default=str(ROOT / ".env"))
    ap.add_argument("--model", default="", help="强制指定模型，跳过推荐")
    args = ap.parse_args()

    prof = hardware.detect(ROOT)
    rec = hardware.recommend(prof)
    if args.model:
        rec["model"] = args.model
        rec["why"] = "手动指定"
        rec["env"] = hardware.env_lines(
            prof, args.model, bool(rec.get("vector")), float(rec.get("agent_timeout") or 2.5))

    if args.write_env:
        print(_write_env(Path(args.env_file), rec["env"]))
    if args.json:
        print(json.dumps({
            "profile": {
                "os": prof.os,
                "arch": prof.arch,
                "cpu_count": prof.cpu_count,
                "ram_gb": prof.ram_gb,
                "gpus": [{"name": g.name, "vram_gb": g.vram_gb} for g in prof.gpus],
                "disk_free_gb": prof.disk_free_gb,
                "apple_silicon": prof.apple_silicon,
            },
            "recommend": {
                "model": rec["model"],
                "tier": rec["tier"],
                "why": rec["why"],
                "vector": rec["vector"],
                "agent_timeout": rec["agent_timeout"],
            },
            "env": rec["env"],
        }, ensure_ascii=False, indent=2))
        return 0

    print("=" * 68)
    print("  本机硬件 / 本地小模型推荐")
    print("=" * 68)
    print(f"  {prof.summary()}")
    print()
    print(f"  推荐模型：{rec['model'] or '不跑本地模型'}")
    print(f"  档位：{rec['tier']}")
    print(f"  原因：{rec['why']}")
    print(f"  向量检索：{'开' if rec['vector'] else '关'}")
    print(f"  子 agent 超时：{rec['agent_timeout']:g}s")
    print()
    print("  .env 推荐：")
    for line in rec["env"]:
        print("    " + line)
    print()
    if rec["model"]:
        print(f"  拉模型：ollama pull {rec['model']}")
        if rec["vector"]:
            print("  建索引：python3 scripts/local_rag_index.py")
    else:
        print("  这台机器不建议跑本地模型；主回复用云端，子 agent 也走云端或 node。")
    return 0


def _write_env(path: Path, lines: list[str]) -> str:
    marker = "# ===== 本机推荐"
    old = path.read_text(encoding="utf-8", errors="ignore") if path.exists() else ""
    if marker in old:
        return f"已存在推荐块，未重复写入：{path}"
    block = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(old.rstrip() + "\n\n" + block, encoding="utf-8")
    return f"已追加到 {path}"


if __name__ == "__main__":
    raise SystemExit(main())
