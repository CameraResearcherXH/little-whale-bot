#!/usr/bin/env python3
# scripts/prepare_third_party.py
"""三方插件 / 爬虫的配置助手（一条龙）。

很多三方能力不是装个包就行，还要 cookie / key / 本地 API：
  · pixiv 搜图：PIXR_COOKIE（PHPSESSID）
  · 联网搜索：TAVILY_API_KEY
  · 点歌/翻唱搜歌：NETEASE_API（本机 NeteaseCloudMusicApi）
  · 识图 / 云端语音：DASHSCOPE_API_KEY

用法：
    python3 scripts/prepare_third_party.py                 # 只看现状 + 指引
    python3 scripts/prepare_third_party.py --write \
        --pixiv-cookie 12345678_xxxxxxxx \
        --tavily-key tvly-xxxx \
        --netease-api http://127.0.0.1:3000

    # 只检查，不写
    python3 scripts/prepare_third_party.py --check

安全：
  · 只写 .env，不碰代码；
  · 已存在的键默认**不覆盖**（除非加 --force）；
  · 输出一律打码（只显示前 4 位 + ***）。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"

ITEMS = [
    ("PIXR_COOKIE", "pixiv 搜图（网页 cookie）",
     "跑 scripts/pixiv_get_cookie.py 登录后拿 PHPSESSID，或浏览器 F12 复制"),
    ("TAVILY_API_KEY", "联网搜索 [[SEARCH]]",
     "https://tavily.com 注册，免费额度够个人用"),
    ("NETEASE_API", "网易云点歌 / 翻唱搜歌",
     "本机跑 NeteaseCloudMusicApi（默认 http://127.0.0.1:3000）"),
    ("DASHSCOPE_API_KEY", "识图 / 云端语音 CosyVoice",
     "阿里云百炼控制台 → API-KEY"),
    ("GLM_API_KEY", "GLM 备用模型",
     "https://open.bigmodel.cn 控制台"),
]


def read_env() -> dict:
    d = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                d[k.strip()] = v.strip()
    return d


def mask(v: str) -> str:
    v = str(v or "")
    if not v:
        return "（空）"
    if len(v) <= 6:
        return v[:2] + "***"
    return v[:4] + "***" + v[-2:]


def write_env(pairs: dict, force: bool = False) -> list[str]:
    """只更新指定键；保留注释和顺序。返回改动列表。"""
    if not ENV.exists():
        shutil.copy(ROOT / ".env.example", ENV)
    lines = ENV.read_text(encoding="utf-8", errors="ignore").splitlines()
    changed, seen = [], set()
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k = s.split("=", 1)[0].strip()
        if k not in pairs:
            continue
        seen.add(k)
        old = s.split("=", 1)[1].strip()
        new = str(pairs[k])
        if old and not force and old != new:
            changed.append(f"{k}：已有值，跳过（{mask(old)}）")
            continue
        if old != new:
            lines[i] = f"{k}={new}"
            changed.append(f"{k}：{mask(old)} → {mask(new)}")
    missing = [k for k in pairs if k not in seen]
    if missing:
        lines.append("")
        lines.append("# ---- prepare_third_party 追加 ----")
        for k in missing:
            lines.append(f"{k}={pairs[k]}")
            changed.append(f"{k}：新增 {mask(pairs[k])}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def check() -> None:
    d = read_env()
    print("=" * 68)
    print("  三方插件配置现状")
    print("=" * 68)
    for key, name, hint in ITEMS:
        v = d.get(key, "")
        icon = "✅" if v else "·"
        print(f"  {icon} {name:<24} {key}={mask(v) if v else '（未配）'}")
        if not v:
            print(f"      → {hint}")
    # 本机服务探活
    try:
        import socket
        from urllib.parse import urlparse
        u = urlparse(d.get("NETEASE_API", "http://127.0.0.1:3000"))
        host, port = u.hostname or "127.0.0.1", u.port or 3000
        with socket.create_connection((host, port), timeout=1.5):
            print(f"  ✅ 网易云 API 在线：{host}:{port}")
    except Exception:
        print("  · 网易云 API 没在听（点歌/翻唱搜歌会失败；不影响聊天）")
    print("\n更多：docs/deploy-local.md §7")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--force", action="store_true", help="覆盖已有值")
    ap.add_argument("--pixiv-cookie", default="")
    ap.add_argument("--tavily-key", default="")
    ap.add_argument("--netease-api", default="")
    ap.add_argument("--dashscope-key", default="")
    ap.add_argument("--glm-key", default="")
    args = ap.parse_args()

    pairs = {}
    if args.pixiv_cookie:
        c = args.pixiv_cookie.strip()
        if c and "=" not in c:
            c = f"PHPSESSID={c}"
        pairs["PIXR_COOKIE"] = c
    if args.tavily_key:
        pairs["TAVILY_API_KEY"] = args.tavily_key.strip()
    if args.netease_api:
        pairs["NETEASE_API"] = args.netease_api.strip()
    if args.dashscope_key:
        pairs["DASHSCOPE_API_KEY"] = args.dashscope_key.strip()
    if args.glm_key:
        pairs["GLM_API_KEY"] = args.glm_key.strip()

    if pairs and not args.check:
        changed = write_env(pairs, force=args.force)
        print("已更新 .env：")
        for c in changed or ["（没有变化）"]:
            print("  · " + c)
        print("\n⚠️ Docker 用户：docker compose up -d --force-recreate bot 才重新读 env_file")
    check()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
