#!/usr/bin/env python3
# scripts/pack_assets.py
"""把三方插件的**公共资源**打成分发包（不进 git，放 GitHub Release / 网盘）。

为什么需要：
  · 发行仓（make_dist）故意排除 `data/`：里面有记忆、表情包、聊天记录等隐私；
  · 但宠物（petpet 68M）、OCR 模型（16M）这类是三方插件的纯资源，
    新用户没有就「摸头/OCR 用不了」，还以为框架坏了；
  · 资源不能进 git（体积 + 100MB 单文件限制），所以单独打 zip + sha256 清单。

只打白名单目录，**默认排除**：memes / stickers / memory / profiles / llm_trace /
uploads / images / dialogue（用户内容与隐私）。

用法：
    python scripts/pack_assets.py                       # 打全部分包到 dist_assets/
    python scripts/pack_assets.py --only petpet,ocr
    python scripts/pack_assets.py --dest /tmp/assets
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 包名 → (源目录, 解包落点【相对 data/】, 说明)
PACKS = {
    "petpet": ("data/petpet", "petpet", "摸头/拍一拍 GIF 模板与字体"),
    "ocr": ("data/ocr", "ocr", "OCR 模型与字典"),
    "jinriyunshi-cache": ("data/jinriyunshi/cache", "jinriyunshi/cache", "今日运势缓存（壁纸缓存不回放）"),
}

SKIP_DIRS = {"__pycache__", ".git", "temp", "tmp"}
SKIP_NAMES = {"Thumbs.db", "desktop.ini", "meme_list.yml.lock"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _iter_files(src: Path):
    for p in sorted(src.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(src).parts[:-1]):
            continue
        if p.name in SKIP_NAMES:
            continue
        yield p


def pack_one(name: str, dest: Path) -> dict | None:
    rel_src, target, desc = PACKS[name]
    src = ROOT / rel_src
    if not src.is_dir():
        print(f"[跳过] {name}: 目录不存在 {src}")
        return None
    files = list(_iter_files(src))
    if not files:
        print(f"[跳过] {name}: 空目录")
        return None
    zip_path = dest / f"{name}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.relative_to(src).as_posix())
    entry = {
        "name": name,
        "dir": target,
        "zip": zip_path.name,
        "sha256": _sha256(zip_path),
        "bytes": zip_path.stat().st_size,
        "files": len(files),
        "desc": desc,
    }
    print(f"[打包] {name}: {len(files)} 个文件 → {zip_path} "
          f"({entry['bytes'] / 1048576:.1f} MB)")
    return entry


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dest", default="dist_assets", help="输出目录（默认 dist_assets/）")
    ap.add_argument("--only", default="", help="只打这些包，逗号分隔")
    args = ap.parse_args()

    names = [n.strip() for n in args.only.split(",") if n.strip()] or list(PACKS)
    unknown = [n for n in names if n not in PACKS]
    if unknown:
        print(f"未知包名: {unknown}；可选: {list(PACKS)}")
        return 2

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    packs = [e for n in names if (e := pack_one(n, dest))]
    manifest = {
        "version": 1,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "解包落点相对 data/；用 scripts/fetch_assets.py 校验并安装",
        "packs": packs,
    }
    mf = dest / "manifest.json"
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    total = sum(p["bytes"] for p in packs)
    print(f"\n完成：{len(packs)} 个包，共 {total / 1048576:.1f} MB → {mf}")
    print("发给用户时：manifest.json + 各 zip 放同一个目录（或同一个 Release）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
