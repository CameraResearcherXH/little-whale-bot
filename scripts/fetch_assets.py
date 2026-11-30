#!/usr/bin/env python3
# scripts/fetch_assets.py
"""安装三方插件公共资源包（petpet / OCR / …），带 sha256 校验。

配套 `scripts/pack_assets.py`。发行仓不含 `data/`，新用户需要单独拿资源包：
  · 把 Release 里的 manifest.json + *.zip 放进同一个目录，然后：
        python scripts/fetch_assets.py --zip-dir ./assets --write
  · 或者让脚本下载（只下载你显式给出的 URL，不做任何后台网络请求）：
        python scripts/fetch_assets.py --zip-dir ./assets \
            --url petpet=https://example.com/petpet.zip --write

默认 dry-run：只校验、打印会装到哪里，不写文件。加 `--write` 才解包。
解包永远落在 `data/<manifest 里的 dir>` 内，带路径逃逸检查。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import urllib.request
import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_DOWNLOAD = 512 * 1024 * 1024  # 512MB，资源包不该更大


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_extract(zip_path: Path, target: Path) -> int:
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts or ":" in name:
                raise SystemExit(f"zip 内含非法路径: {info.filename!r}")
            out = (target / name).resolve()
            if not str(out).startswith(str(target)):
                raise SystemExit(f"zip 路径逃逸: {info.filename!r}")
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            n += 1
    return n


def _download(url: str, dest: Path) -> None:
    print(f"[下载] {url}")
    with urllib.request.urlopen(url, timeout=120) as r, dest.open("wb") as f:
        total = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_DOWNLOAD:
                raise SystemExit("下载超过 512MB，已中止")
            f.write(chunk)
    print(f"       {total / 1048576:.1f} MB → {dest}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip-dir", required=True, help="manifest.json 与 zip 所在目录")
    ap.add_argument("--manifest", default="", help="默认 <zip-dir>/manifest.json")
    ap.add_argument("--data-dir", default=str(ROOT / "data"), help="默认项目 data/")
    ap.add_argument("--url", action="append", default=[], metavar="NAME=URL",
                    help="缺包时从这个 URL 下载（可多次）")
    ap.add_argument("--only", default="", help="只装这些包，逗号分隔")
    ap.add_argument("--write", action="store_true", help="真正解包（默认只检查）")
    args = ap.parse_args()

    zip_dir = Path(args.zip_dir)
    mf_path = Path(args.manifest) if args.manifest else zip_dir / "manifest.json"
    if not mf_path.exists():
        print(f"找不到清单: {mf_path}")
        return 2
    manifest = json.loads(mf_path.read_text(encoding="utf-8"))
    urls = {}
    for item in args.url:
        if "=" not in item:
            print(f"--url 需要 NAME=URL，收到 {item!r}")
            return 2
        k, v = item.split("=", 1)
        urls[k.strip()] = v.strip()

    only = {n.strip() for n in args.only.split(",") if n.strip()}
    data_dir = Path(args.data_dir).resolve()
    packs = [p for p in manifest.get("packs", [])
             if not only or p["name"] in only]
    if not packs:
        print("清单里没有要装的包")
        return 2

    bad = 0
    for p in packs:
        name = p["name"]
        target = (data_dir / p["dir"]).resolve()
        if not str(target).startswith(str(data_dir)):
            print(f"[拒绝] {name}: 解包落点越界 {target}")
            bad += 1
            continue
        zip_path = zip_dir / p["zip"]
        with tempfile.TemporaryDirectory() as td:
            if not zip_path.exists() and name in urls:
                zip_path = Path(td) / p["zip"]
                _download(urls[name], zip_path)
            if not zip_path.exists():
                print(f"[缺失] {name}: {zip_path}（可用 --url {name}=...）")
                bad += 1
                continue
            digest = _sha256(zip_path)
            if digest != p.get("sha256"):
                print(f"[校验失败] {name}: sha256 不匹配\n  期望 {p.get('sha256')}\n  实际 {digest}")
                bad += 1
                continue
            print(f"[校验通过] {name} → {target}"
                  f"（{p.get('files', '?')} 个文件，{p.get('bytes', 0) / 1048576:.1f} MB）")
            if args.write:
                n = _safe_extract(zip_path, target)
                print(f"           已解包 {n} 个文件")

    if bad:
        print(f"\n有 {bad} 个包没装成功")
        return 1
    print("\n完成" + ("（dry-run，加 --write 才会写入）" if not args.write else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
