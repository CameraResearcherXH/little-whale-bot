#!/usr/bin/env python3
# webui/server.py
"""小白 WebUI：不写代码也能改人格、分配模型、开关功能、装三方资源。

为什么是独立小服务：
  · 不改 bot 本体（`core/` `services/` `plugins/` 一行不动），坏了也不影响聊天；
  · 只用 Python 标准库，不需要额外依赖、不需要重新 build 镜像；
  · 默认只监听 127.0.0.1，必须带 token，公网请走 SSH 隧道（见 docs/onboarding-and-migration.md）。

启动（在项目根目录）：
    WEBUI_TOKEN=换成你的长随机串 python webui/server.py
    # 浏览器打开 http://127.0.0.1:8787

能力（只碰白名单，不碰代码）：
  · 人格卡：列出 / 新建 / 编辑 / 停用（移到回收站，不真删）
  · 模型分配：ROLEPLAY / JUDGE / AUDIT / VISION / … 各角色的 provider + model
  · 运行开关：NODE_COMPUTE / POWER_MODE / GROUP_WATCH_MODE / DRY_RUN / 思考档
  · 资源包：上传 zip 解到 data/ 的指定目录（petpet / ocr / stickers …），带路径逃逸检查
  · 状态：人格字数、data 各目录大小、磁盘剩余、最近日志（可选）

安全：
  · 无 token 拒绝启动；登录写 HttpOnly + SameSite=Strict Cookie；
  · 写操作要求自定义头 X-WebUI: 1（跨站表单带不上，防 CSRF）；
  · 所有写路径都做 containment，拒绝 `..` / 绝对路径 / 符号链接；
  · 不读取、不显示任何 `.env` 中的密钥值（只显示白名单里的非敏感项）。
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import importlib.util
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
PERSONA_DIR = ROOT / "services" / "Personality"
DATA_DIR = ROOT / "data"
TRASH_DIR = DATA_DIR / "webui_trash"
COOKIE = "whale_webui"

# 可编辑的 .env 项（只放非敏感、部署时常改的）
ENV_FIELDS = {
    "DEFAULT_PERSONA": ("默认人格名", "text"),
    # ---- 部署模式 / 能力开关（2026-12-02）----
    "NODE_COMPUTE": ("算力机总开关（0=纯本地）", "bool"),
    "NODE_RAG": ("检索走哪边（1=node / 0=本地）", "bool"),
    "NODE_LIBRARY": ("图书馆（1=node / 0=本地）", "bool"),
    "NODE_STYLE": ("风格蒸馏（1=云端 / 0=本地样本）", "bool"),
    "NODE_TOOL": ("工具总开关（0=工具也走本地）", "bool"),
    "NODE_MEMORY": ("记忆（保留项，本地）", "bool"),
    "NODE_ARCHIVE": ("档案（保留项，本地）", "bool"),
    "NODE_DRAW": ("画图（1=node / 0=本地 ComfyUI）", "bool"),
    "NODE_COVER": ("翻唱（1=node / 0=本地命令）", "bool"),
    "NODE_TTS": ("语音（1=node / 0=edge-tts）", "bool"),
    "NODE_VIDEO": ("视频理解（保留项）", "bool"),
    "NODE_REFLECT": ("两天复盘（1=node / 0=本地模型）", "bool"),
    "LLM_QUOTA_DEFAULT": ("群/人默认每日 token", "text"),
    "LLM_DAILY_BUDGET": ("全局日预算（0=不刹车）", "text"),
    "AGENT_BASE_URL": ("算力机 Agent 地址", "text"),
    "LOCAL_LLM_URL": ("本地 Ollama 地址", "text"),
    "LOCAL_LLM_MODEL": ("本地小模型", "text"),
    "LOCAL_RAG_VECTOR": ("本地向量检索（1=开）", "bool"),
    "LOCAL_EMBED_MODEL": ("本地 embedding 模型", "text"),
    "LOCAL_COMFY_URL": ("本地 ComfyUI 地址", "text"),
    "LOCAL_COVER_CMD": ("本地翻唱命令", "text"),
    "LOCAL_TTS_VOICE": ("本地 TTS 音色", "text"),
    "POWER_MODE": ("成本档位（full/eco）", "enum:full,eco"),
    "GROUP_WATCH_MODE": ("群聊观察（full=全看/lite=只看硬信号）", "enum:full,lite"),
    "PROACTIVE_DRY_RUN": ("主动消息演练（true=只打日志）", "enum:true,false"),
    "REASONING_EFFORT": ("思考档位（推理模型）", "enum:low,medium,high,off,auto"),
    "CODE_AGENT": ("改代码方式（普通用户请用 off）", "enum:off,self_tool,harness"),
    "ROLEPLAY_PROVIDER": ("主对话 provider", "text"),
    "ROLEPLAY_MODEL": ("主对话模型", "text"),
    "JUDGE_PROVIDER": ("心情判读 provider", "text"),
    "JUDGE_MODEL": ("心情判读模型", "text"),
    "AUDIT_PROVIDER": ("收发件人审核 provider", "text"),
    "AUDIT_MODEL": ("收发件人审核模型", "text"),
    "VISION_PROVIDER": ("识图 provider", "text"),
    "VISION_MODEL": ("识图模型", "text"),
    "EXPRESSION_PROVIDER": ("表达学习 provider", "text"),
    "EXPRESSION_MODEL": ("表达学习模型", "text"),
    "CONV_STATE_PROVIDER": ("对话状态 provider", "text"),
    "CONV_STATE_MODEL": ("对话状态模型", "text"),
    "PROFILE_PROVIDER": ("档案挖掘 provider", "text"),
    "PROFILE_MODEL": ("档案挖掘模型", "text"),
    "REFEREE_PROVIDER": ("三方差分 provider", "text"),
    "REFEREE_MODEL": ("三方差分模型", "text"),
}

ASSET_TARGETS = {
    "petpet": "petpet",
    "ocr": "ocr",
    "steam_judger": "steam_judger",
    "bittorrents": "bittorrents",
    "video_understand": "video_understand",
    "jinriyunshi/cache": "jinriyunshi/cache",
    "stickers": "stickers",
    "memes": "memes",
}

DATA_SHOW = ("petpet", "ocr", "steam_judger", "bittorrents", "video_understand",
             "jinriyunshi", "stickers", "memes", "memory", "profiles")

NAME_RE = re.compile(r"^[\w\u4e00-\u9fff·\- ]{1,32}$")
MAX_PERSONA_CHARS = 30000
MAX_UPLOAD = 512 * 1024 * 1024
TOKEN = ""
TOKEN_HEX = ""
UI_PATH = Path(__file__).resolve().parent / "ui.html"


def _page() -> str:
    """每次读盘，改 ui.html 刷新即生效（不用重启 WebUI）。"""
    try:
        return UI_PATH.read_text(encoding="utf-8")
    except OSError:
        return "<h1>WebUI 缺少 ui.html</h1><p>请确认 webui/ui.html 与 server.py 在同一目录。</p>"


def _now() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def _read_env() -> dict:
    out = {}
    if not ENV_PATH.exists():
        return out
    try:
        raw = ENV_PATH.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def _env_value(val: str) -> str:
    """带空格 / # / 引号的值加双引号，其余原样（docker compose env_file 认）。"""
    if re.search(r'[\s#"]', val):
        return '"' + val.replace('"', '\\"') + '"'
    return val


def _write_env(updates: dict) -> None:
    raw = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    shutil.copy2(ENV_PATH, ENV_PATH.with_name(f".env.webui_bak_{_now()}"))
    lines = raw.splitlines()
    seen = set()
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key = s.split("=", 1)[0].strip()
        if key in updates:
            lines[i] = f"{key}={_env_value(updates[key])}"
            seen.add(key)
    for key, val in updates.items():
        if key not in seen:
            lines.append(f"{key}={_env_value(val)}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _disk_free() -> str:
    try:
        u = shutil.disk_usage(str(ROOT))
        return f"{u.free / 1073741824:.1f} GB 可用 / {u.total / 1073741824:.1f} GB"
    except OSError:
        return "未知"


_SIZE_CACHE: dict = {}


def _dir_size(path: Path) -> int:
    """带 5 分钟缓存：data/jinriyunshi 有 2G+ 壁纸缓存，每次刷新都扫会很慢。"""
    key = str(path)
    hit = _SIZE_CACHE.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    total = 0
    try:
        if os.name != "nt":
            out = subprocess.run(["du", "-sb", str(path)], capture_output=True, timeout=15)
            total = int(out.stdout.split()[0])
        else:
            raise OSError("no du on windows")
    except Exception:
        try:
            for f in path.rglob("*"):
                if f.is_file() and not f.is_symlink():
                    total += f.stat().st_size
        except OSError:
            pass
    _SIZE_CACHE[key] = (time.time(), total)
    return total


def _personas() -> list:
    default = _read_env().get("DEFAULT_PERSONA", "")
    out = []
    if PERSONA_DIR.is_dir():
        for p in sorted(PERSONA_DIR.glob("*.txt")):
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            out.append({
                "name": p.stem,
                "chars": len(text.strip()),
                "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                "is_default": p.stem == default,
                "too_long": len(text) > MAX_PERSONA_CHARS,
            })
    return out


# ============================================================
# 数据只读视图（记忆 / 档案 / 用量 / 表情 / 能力）
# ============================================================
CAPS = [
    ("rag", "检索", "NODE_RAG"), ("library", "图书馆", "NODE_LIBRARY"),
    ("style", "风格", "NODE_STYLE"), ("tool", "工具", "NODE_TOOL"),
    ("memory", "记忆", "NODE_MEMORY"), ("archive", "档案", "NODE_ARCHIVE"),
    ("draw", "画图", "NODE_DRAW"), ("cover", "翻唱", "NODE_COVER"),
    ("tts", "语音", "NODE_TTS"), ("video", "视频", "NODE_VIDEO"),
    ("reflect", "复盘", "NODE_REFLECT"),
]


def _truthy(v: str) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on", "node")


def _capabilities() -> list:
    env = _read_env()
    master = env.get("NODE_COMPUTE", "1")
    master_on = _truthy(master)
    has_edge = importlib.util.find_spec("edge_tts") is not None
    local_ok = {
        "draw": bool(env.get("LOCAL_COMFY_URL")),
        "cover": bool(env.get("LOCAL_COVER_CMD")),
        "tts": has_edge or bool(env.get("LOCAL_TTS_CMD")),
        "reflect": bool(env.get("ROLEPLAY_API_KEY") or env.get("DEEPSEEK_API_KEY")
                        or env.get("XAI_API_KEY") or env.get("PROVIDER_MYPROXY_API_KEY")),
    }
    out = []
    for cap, name, key in CAPS:
        raw = str(env.get(key, "") or "").strip()
        node = master_on and (_truthy(raw) if raw else True)
        if cap in ("draw", "cover", "tts", "video"):
            tool_raw = str(env.get("NODE_TOOL", "") or "").strip()
            if master_on and tool_raw and not _truthy(tool_raw):
                node = False
        ok = local_ok.get(cap, True)
        out.append({"cap": cap, "name": name, "env": key, "node": node,
                    "backend": "node" if node else "local",
                    "local_ready": ok,
                    "why": "" if ok else "本地后端未配置"})
    return out


def _quota() -> dict:
    env = _read_env()
    try:
        default = int(float(env.get("LLM_QUOTA_DEFAULT", "1000000") or 0))
    except Exception:
        default = 1000000
    q = {"default": default, "global_limit": 0, "groups": {}, "users": {},
         "used_today": 0, "top": []}
    try:
        q["global_limit"] = int(float(env.get("LLM_DAILY_BUDGET", "0") or 0))
    except Exception:
        pass
    try:
        p = DATA_DIR / "budget_quota.json"
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8") or "{}")
            q["groups"] = dict(d.get("groups") or {})
            q["users"] = dict(d.get("users") or {})
    except Exception:
        pass
    try:
        rows = _sqlite_rows(
            DATA_DIR / "llm_usage.db",
            "SELECT session, sum(prompt+completion) t FROM usage "
            "WHERE day=? GROUP BY session ORDER BY t DESC LIMIT 8",
            (time.strftime("%Y-%m-%d"),))
        q["top"] = [{"session": str(r["session"] or ""), "tokens": int(r["t"] or 0)}
                    for r in rows]
        tot = _sqlite_rows(
            DATA_DIR / "llm_usage.db",
            "SELECT sum(prompt+completion) t FROM usage WHERE day=?",
            (time.strftime("%Y-%m-%d"),))
        q["used_today"] = int((tot[0]["t"] if tot else 0) or 0)
    except Exception:
        pass
    return q


def _sqlite_rows(path: Path, sql: str, args=()) -> list:
    if not path.exists():
        return []
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        c.row_factory = sqlite3.Row
        rows = c.execute(sql, args).fetchall()
        c.close()
        return rows
    except Exception:
        return []


def _memory_stats() -> dict:
    idx = DATA_DIR / "memory" / "index.json"
    if idx.exists():
        try:
            d = json.loads(idx.read_text(encoding="utf-8") or "{}")
            items = [x for x in (d.get("items") or [])
                     if x.get("status", "active") == "active"]
            kinds = {}
            for x in items:
                kinds[x.get("kind", "?")] = kinds.get(x.get("kind", "?"), 0) + 1
            last = max([float(x.get("created_at") or 0) for x in items] or [0])
            return {"backend": "json", "count": len(items), "kinds": kinds,
                    "last": time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else ""}
        except Exception:
            pass
    rows = _sqlite_rows(DATA_DIR / "memory.db",
                        "SELECT kind, count(*) n, max(ts) last FROM memories "
                        "WHERE status='active' GROUP BY kind")
    kinds = {str(r["kind"] or "?"): int(r["n"] or 0) for r in rows}
    last = max([float(r["last"] or 0) for r in rows] or [0])
    return {"backend": "sqlite", "count": sum(kinds.values()), "kinds": kinds,
            "last": time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else ""}


def _memory_items(q: str = "", limit: int = 50, offset: int = 0) -> dict:
    q = str(q or "").strip()
    limit = max(1, min(200, int(limit or 50)))
    offset = max(0, int(offset or 0))
    idx = DATA_DIR / "memory" / "index.json"
    items = []
    if idx.exists():
        try:
            d = json.loads(idx.read_text(encoding="utf-8") or "{}")
            for x in (d.get("items") or []):
                if x.get("status", "active") != "active":
                    continue
                text = " ".join(str(x.get(k) or "") for k in ("title", "summary", "tags"))
                if q and q.lower() not in text.lower():
                    continue
                items.append({
                    "id": str(x.get("id") or ""),
                    "title": str(x.get("title") or ""),
                    "summary": str(x.get("summary") or ""),
                    "kind": str(x.get("kind") or ""),
                    "about_qq": str(x.get("about_qq") or ""),
                    "importance": x.get("importance"),
                    "emotion_hit": bool(x.get("emotion_hit")),
                    "at": time.strftime("%m-%d %H:%M",
                                        time.localtime(float(x.get("created_at") or 0))),
                })
        except Exception:
            items = []
        items.sort(key=lambda x: x["at"], reverse=True)
        return {"backend": "json", "total": len(items),
                "items": items[offset:offset + limit]}
    sql = ("SELECT id,title,detail,kind,about_qq,importance,emotion_hit,ts "
           "FROM memories WHERE status='active'")
    args = []
    if q:
        sql += " AND (title LIKE ? OR detail LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
    args += [limit, offset]
    rows = _sqlite_rows(DATA_DIR / "memory.db", sql, tuple(args))
    total = _sqlite_rows(DATA_DIR / "memory.db",
                         "SELECT count(*) n FROM memories WHERE status='active'")
    return {"backend": "sqlite",
            "total": int(total[0]["n"] or 0) if total else len(rows),
            "items": [{
                "id": str(r["id"] or ""), "title": str(r["title"] or ""),
                "summary": str(r["detail"] or "")[:160],
                "kind": str(r["kind"] or ""), "about_qq": str(r["about_qq"] or ""),
                "importance": r["importance"], "emotion_hit": bool(r["emotion_hit"]),
                "at": time.strftime("%m-%d %H:%M", time.localtime(float(r["ts"] or 0))),
            } for r in rows]}


def _archive_items(q: str = "", limit: int = 50) -> dict:
    q = str(q or "").strip()
    limit = max(1, min(200, int(limit or 50)))
    sql = "SELECT ts,gid,qq,who,kind,text FROM archive"
    args = []
    if q:
        sql += " WHERE text LIKE ? OR who LIKE ?"
        args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY ts DESC LIMIT ?"
    args.append(limit)
    rows = _sqlite_rows(DATA_DIR / "archive.db", sql, tuple(args))
    return {"total": len(rows), "items": [{
        "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r["ts"] or 0))),
        "gid": str(r["gid"] or ""), "qq": str(r["qq"] or ""),
        "who": str(r["who"] or ""), "kind": str(r["kind"] or ""),
        "text": str(r["text"] or "")[:300],
    } for r in rows]}


def _usage(days: int = 1) -> dict:
    days = max(1, min(30, int(days or 1)))
    since = time.time() - days * 86400
    rows = _sqlite_rows(
        DATA_DIR / "llm_usage.db",
        "SELECT purpose, sum(prompt) p, sum(completion) c, count(*) n, "
        "avg(latency_ms) ms FROM usage WHERE ts>=? GROUP BY purpose ORDER BY (p+c) DESC",
        (since,))
    by_purpose = [{"purpose": str(r["purpose"] or ""),
                   "prompt": int(r["p"] or 0), "completion": int(r["c"] or 0),
                   "calls": int(r["n"] or 0), "ms": round(float(r["ms"] or 0))}
                  for r in rows]
    sess = _sqlite_rows(
        DATA_DIR / "llm_usage.db",
        "SELECT session, sum(prompt+completion) t FROM usage WHERE ts>=? "
        "GROUP BY session ORDER BY t DESC LIMIT 10", (since,))
    by_session = [{"session": str(r["session"] or ""), "tokens": int(r["t"] or 0)}
                  for r in sess]
    total = sum(x["prompt"] + x["completion"] for x in by_purpose)
    return {"days": days, "total": total, "by_purpose": by_purpose,
            "by_session": by_session}


def _stickers() -> dict:
    idx = DATA_DIR / "stickers" / "index.json"
    tags: dict = {}
    try:
        d = json.loads(idx.read_text(encoding="utf-8") or "{}")
        for sid, info in d.items():
            if not isinstance(info, dict):
                continue
            tag = str(info.get("tag") or "未分类")
            path = str(info.get("path") or "")
            item = tags.setdefault(tag, {"tag": tag, "count": 0, "samples": []})
            item["count"] += 1
            if path and len(item["samples"]) < 12:
                try:
                    rel = str(Path(path).resolve().relative_to(ROOT.resolve()))
                except Exception:
                    rel = path
                if (ROOT / rel).is_file():
                    item["samples"].append(rel)
    except Exception:
        pass
    out = sorted(tags.values(), key=lambda x: -x["count"])
    return {"total": sum(x["count"] for x in out), "tags": out}


def _plugins() -> list:
    out = []
    base = ROOT / "plugins" / "third"
    if not base.is_dir():
        return out
    for p in sorted(base.iterdir()):
        if not p.is_dir() or p.name.startswith((".", "_")):
            continue
        meta = {}
        t = p / "plugin.toml"
        if t.exists():
            try:
                txt = t.read_text(encoding="utf-8", errors="ignore")
                for line in txt.splitlines():
                    if "=" in line and not line.strip().startswith("#"):
                        k, v = line.split("=", 1)
                        if k.strip() in ("name", "desc", "description", "version"):
                            meta[k.strip()] = v.strip().strip('"').strip("'")
            except Exception:
                pass
        out.append({
            "name": p.name,
            "has_toml": t.exists(),
            "title": meta.get("name") or p.name,
            "desc": meta.get("desc") or meta.get("description") or "",
            "version": meta.get("version") or "",
        })
    return out


def _media_path(rel: str) -> Path | None:
    """只允许 data/ 下指定目录的图片，防目录穿越。"""
    roots = [DATA_DIR / x for x in
             ("stickers", "profile_cards", "avatars", "uploads", "memes", "images")]
    try:
        p = (ROOT / str(rel or "")).resolve()
    except Exception:
        return None
    if not p.is_file() or p.suffix.lower() not in (
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        return None
    for r in roots:
        try:
            p.relative_to(r.resolve())
            return p
        except Exception:
            continue
    return None


def _state() -> dict:
    env = _read_env()
    env_rows = []
    for key, (label, kind) in ENV_FIELDS.items():
        env_rows.append({"key": key, "label": label, "kind": kind, "value": env.get(key, "")})
    data_rows = []
    for name in DATA_SHOW:
        p = DATA_DIR / name
        if p.exists():
            data_rows.append({"name": name, "mb": round(_dir_size(p) / 1048576, 1)})
    _st = _stickers()
    return {
        "root": str(ROOT),
        "personas": _personas(),
        "env": env_rows,
        "env_readable": ENV_PATH.exists() and os.access(ENV_PATH, os.R_OK),
        "data": data_rows,
        "disk": _disk_free(),
        "asset_targets": sorted(ASSET_TARGETS),
        "max_persona_chars": MAX_PERSONA_CHARS,
        "capabilities": _capabilities(),
        "quota": _quota(),
        "memory": _memory_stats(),
        "stickers": {"total": _st["total"], "tags": len(_st["tags"])},
        "usage": _usage(1),
        "plugins": _plugins(),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _safe_asset_target(name: str) -> Path | None:
    rel = ASSET_TARGETS.get((name or "").strip())
    if not rel:
        return None
    target = (DATA_DIR / rel).resolve()
    if not str(target).startswith(str(DATA_DIR.resolve())):
        return None
    return target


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
                raise ValueError(f"zip 内含非法路径: {info.filename}")
            out = (target / name).resolve()
            if not str(out).startswith(str(target)):
                raise ValueError(f"zip 路径逃逸: {info.filename}")
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            n += 1
    return n


# 旧的内嵌页面已拆到 webui/ui.html（2026-12-02）


class Handler(BaseHTTPRequestHandler):
    server_version = "WhaleWebUI/1.0"

    def log_message(self, fmt, *args):  # 只留一行，别刷屏
        if self.path.startswith("/api/"):
            print(f"[webui] {self.address_string()} {self.command} {urlparse(self.path).path} "
                  f"{args[1] if len(args) > 1 else ''}")

    # ---------- helpers ----------
    def _authed(self) -> bool:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, TOKEN_HEX):
                return True
        return False

    def _json(self, obj, code=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self) -> bool:
        if self.headers.get("X-WebUI") != "1":
            self._json({"error": "缺少 X-WebUI 头"}, 403)
            return False
        if not self._authed():
            self._json({"error": "未登录"}, 401)
            return False
        return True

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_UPLOAD:
            raise ValueError("请求体过大")
        return self.rfile.read(n) if n else b""

    # ---------- routes ----------
    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            body = _page().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if not self._authed():
            return self._json({"error": "未登录"}, 401)
        if u.path == "/media":
            rel = (parse_qs(u.query).get("path") or [""])[0]
            p = _media_path(rel)
            if not p:
                return self._json({"error": "not found"}, 404)
            try:
                body = p.read_bytes()
            except OSError:
                return self._json({"error": "read failed"}, 500)
            ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/state":
            return self._json(_state())
        if u.path == "/api/memory":
            qs = parse_qs(u.query)
            return self._json(_memory_items(
                (qs.get("q") or [""])[0],
                int((qs.get("limit") or ["50"])[0] or 50),
                int((qs.get("offset") or ["0"])[0] or 0)))
        if u.path == "/api/archive":
            qs = parse_qs(u.query)
            return self._json(_archive_items(
                (qs.get("q") or [""])[0],
                int((qs.get("limit") or ["50"])[0] or 50)))
        if u.path == "/api/usage":
            qs = parse_qs(u.query)
            return self._json(_usage(int((qs.get("days") or ["1"])[0] or 1)))
        if u.path == "/api/stickers":
            return self._json(_stickers())
        if u.path == "/api/plugins":
            return self._json({"plugins": _plugins()})
        if u.path == "/api/persona":
            name = (parse_qs(u.query).get("name") or [""])[0]
            if not NAME_RE.match(name):
                return self._json({"error": "人格名不合法"}, 400)
            p = (PERSONA_DIR / f"{name}.txt").resolve()
            if not str(p).startswith(str(PERSONA_DIR.resolve())) or not p.is_file():
                return self._json({"error": "文件不存在"}, 404)
            text = p.read_text(encoding="utf-8", errors="ignore")
            return self._json({"name": name, "text": text, "chars": len(text.strip())})
        if u.path == "/api/logs":
            return self._json(self._logs())
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/login":
                data = json.loads(self._body() or b"{}")
                tok = str(data.get("token", ""))
                if not hmac.compare_digest(hashlib.sha256(tok.encode()).hexdigest(), TOKEN_HEX):
                    time.sleep(0.4)
                    return self._json({"error": "token 不对"}, 401)
                cookie = f"{COOKIE}={TOKEN_HEX}; Path=/; HttpOnly; SameSite=Strict"
                return self._json({"ok": True}, 200, {"Set-Cookie": cookie})
            if u.path == "/api/logout":
                return self._json({"ok": True}, 200,
                                  {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
            if not self._guard():
                return
            if u.path == "/api/env":
                data = json.loads(self._body() or b"{}")
                updates = {}
                for k, v in data.items():
                    if k not in ENV_FIELDS:
                        return self._json({"error": f"{k} 不在白名单"}, 400)
                    v = str(v).replace("\n", " ").replace("\r", " ").strip()
                    updates[k] = v
                _write_env(updates)
                return self._json({"ok": True, "written": list(updates)})
            if u.path == "/api/persona":
                data = json.loads(self._body() or b"{}")
                name = str(data.get("name", "")).strip()
                text = str(data.get("text", ""))
                if not NAME_RE.match(name):
                    return self._json({"error": "人格名只能中英文/数字/·-_，1–32 字"}, 400)
                if not text.strip():
                    return self._json({"error": "人格卡不能为空"}, 400)
                if len(text) > MAX_PERSONA_CHARS:
                    return self._json({"error": f"超过 {MAX_PERSONA_CHARS} 字上限"}, 400)
                PERSONA_DIR.mkdir(parents=True, exist_ok=True)
                path = (PERSONA_DIR / f"{name}.txt").resolve()
                if not str(path).startswith(str(PERSONA_DIR.resolve())):
                    return self._json({"error": "路径不合法"}, 400)
                path.write_text(text.rstrip() + "\n", encoding="utf-8")
                return self._json({"ok": True, "chars": len(text.strip())})
            if u.path == "/api/upload":
                target_name = (parse_qs(u.query).get("target") or [""])[0]
                target = _safe_asset_target(target_name)
                if not target:
                    return self._json({"error": f"target 只能是 {sorted(ASSET_TARGETS)}"}, 400)
                raw = self._body()
                if not raw:
                    return self._json({"error": "空文件"}, 400)
                tmp = DATA_DIR / f".webui_upload_{_now()}.zip"
                tmp.write_bytes(raw)
                try:
                    n = _safe_extract(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
                return self._json({"ok": True, "files": n, "target": target_name})
            if u.path == "/api/restart":
                if os.getenv("WEBUI_ALLOW_DOCKER", "") != "1":
                    return self._json({"error": "未开启重载（WEBUI_ALLOW_DOCKER=1）"}, 403)
                subprocess.Popen(["docker", "compose", "restart", "bot"],
                                 cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self._json({"ok": True})
        except PermissionError as e:
            return self._json({"error": f"权限不足（{e}）：用 sudo 启动 WebUI，"
                                        f"或把项目目录 chown 给运行用户"}, 403)
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 400)
        return self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        if not self._guard():
            return
        if u.path != "/api/persona":
            return self._json({"error": "not found"}, 404)
        name = (parse_qs(u.query).get("name") or [""])[0]
        if not NAME_RE.match(name):
            return self._json({"error": "人格名不合法"}, 400)
        src = (PERSONA_DIR / f"{name}.txt").resolve()
        if not str(src).startswith(str(PERSONA_DIR.resolve())) or not src.is_file():
            return self._json({"error": "文件不存在"}, 404)
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(TRASH_DIR / f"{_now()}_{name}.txt"))
        return self._json({"ok": True})

    def _logs(self) -> dict:
        if os.getenv("WEBUI_ALLOW_DOCKER", "") != "1":
            return {"lines": ["（读取容器日志需要 WEBUI_ALLOW_DOCKER=1 且在宿主机运行）"]}
        try:
            out = subprocess.run(["docker", "logs", "--tail", "200", "qq-grok-bot"],
                                 capture_output=True, timeout=10)
            text = (out.stdout + out.stderr).decode("utf-8", "ignore").replace("\x00", "")
            return {"lines": text.splitlines()[-200:]}
        except Exception as e:
            return {"lines": [f"读取失败: {type(e).__name__}: {e}"]}


def main() -> int:
    global TOKEN, TOKEN_HEX
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.getenv("WEBUI_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("WEBUI_PORT", "8787")))
    args = ap.parse_args()
    TOKEN = os.getenv("WEBUI_TOKEN", "").strip()
    if len(TOKEN) < 16:
        print("拒绝启动：请设置 WEBUI_TOKEN（至少 16 个字符的随机串）。\n"
              "  Linux: WEBUI_TOKEN=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' ) python webui/server.py")
        return 2
    TOKEN_HEX = hashlib.sha256(TOKEN.encode()).hexdigest()
    print(f"[webui] 项目目录 {ROOT}；监听 http://{args.host}:{args.port}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("[webui] ⚠️ 正在监听非本机地址：请确认前面有反向代理 + HTTPS，或改用 SSH 隧道。")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
