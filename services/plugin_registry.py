# services/plugin_registry.py
"""插件商城：扫描 plugins/third，读元数据，把声明的能力注册成 function calling skill。

双轨元数据：
1. nonebot 原生 `__plugin_meta__`（name / description / usage）—— 所有插件都能有。
2. 可选 `plugin.toml` —— 声明 [[tools]]（name/description/level/handler/scope），
   有才注册工具；没有就只当普通 nonebot 插件，不暴露 skill。

安全：
- 默认 TOOL_AUTO_DISCOVER=0，只注册 TOOL_TRUSTED_PLUGINS 里的目录；
- 显式 TOOL_AUTO_DISCOVER=1 才扫描全部（高风险，仅开发机）；
- 工具 permission 在 llm._run_tool_calls 里强制：safe/confirm/owner；
- 安装前静态扫描（subprocess/os.system/eval/exec/外联）仍由 CLI 做。
"""
import ast
import importlib
import json
import os
import re
import time
from pathlib import Path

try:
    import tomllib
except Exception:  # Python < 3.11
    tomllib = None

ROOT = Path(__file__).resolve().parent.parent
THIRD_DIR = ROOT / "plugins" / "third"
STATE_FILE = Path(os.getenv("PLUGIN_STATE_FILE", "data/plugins.json"))


def _cfg(key: str, default: str = "") -> str:
    """os.environ 优先；NoneBot 自定义键可能只在 driver.config。"""
    v = os.getenv(key)
    if v is not None and str(v).strip() != "":
        return str(v)
    try:
        import nonebot
        v = getattr(nonebot.get_driver().config, key.lower(), None)
        if v is not None and str(v).strip() != "":
            return str(v)
    except Exception:
        pass
    return default


def _trust_config() -> tuple[bool, set[str]]:
    auto = _cfg("TOOL_AUTO_DISCOVER", "0").strip().lower() in (
        "1", "true", "yes", "on")
    raw = _cfg("TOOL_TRUSTED_PLUGINS", "picsearch,tarot")
    return auto, {x.strip() for x in raw.split(",") if x.strip()}


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return {}


def _save_state(d: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def enabled_map() -> dict:
    return dict(_load_state().get("enabled") or {})


def is_enabled(name: str) -> bool:
    return bool(enabled_map().get(str(name), True))


def set_enabled(name: str, value: bool) -> None:
    d = _load_state()
    en = dict(d.get("enabled") or {})
    en[str(name)] = bool(value)
    d["enabled"] = en
    d["updated_at"] = time.time()
    _save_state(d)


def _meta_from_init(path: Path) -> dict:
    """不 import 插件，从 AST 里读 __plugin_meta__ 的字面量字段。"""
    init = path / "__init__.py"
    if not init.exists():
        return {}
    try:
        tree = ast.parse(init.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == "__plugin_meta__":
                try:
                    return ast.literal_eval(node.value)
                except Exception:
                    return {}
    return {}


def _read_toml(path: Path) -> dict:
    f = path / "plugin.toml"
    if not f.exists() or tomllib is None:
        return {}
    try:
        return tomllib.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {}


def scan(root: Path = None) -> list:
    root = Path(root or THIRD_DIR)
    out = []
    if not root.exists():
        return out
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith(("_", ".")):
            continue
        meta = _meta_from_init(p)
        conf = _read_toml(p)
        pl = conf.get("plugin") or {}
        entry = {
            "dir": p.name,
            "name": str(pl.get("name") or meta.get("name") or p.name),
            "version": str(pl.get("version") or meta.get("version") or ""),
            "description": str(pl.get("description") or meta.get("description") or ""),
            "enabled": is_enabled(p.name),
            "tools": list(conf.get("tools") or []),
            "has_upstream": (p / "UPSTREAM.md").exists(),
            "has_license": any((p / x).exists() for x in ("LICENSE", "COPYING", "LICENSE.md")),
        }
        out.append(entry)
    return out


def _resolve(handler: str):
    """'module:func' 或 'pkg.module:func' → callable。"""
    if ":" not in str(handler or ""):
        return None
    mod_name, fn_name = str(handler).split(":", 1)
    try:
        mod = importlib.import_module(mod_name)
        return getattr(mod, fn_name)
    except Exception:
        return None


def register_all() -> dict:
    """把启用插件里声明的 tools 注册到 llm.register_tool。返回统计。"""
    stats = {"plugins": 0, "tools": 0, "skipped": []}
    try:
        from . import llm
        from .tooling.manifest import load_plugin, to_openai_spec
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    _auto, _trusted = _trust_config()
    for e in scan():
        stats["plugins"] += 1
        if not e["enabled"]:
            stats["skipped"].append((e["dir"], "disabled"))
            continue
        # 安全闸门：默认只信任显式清单；未信任的目录连 handler 都不 import。
        if not _auto and e["dir"] not in _trusted:
            stats["skipped"].append((e["dir"], "not_trusted"))
            continue
        # 安装/加载前静态扫描：eval/exec/os.system/pickle.loads 默认直接拒绝。
        _ok, _blockers, _warns = audit_allowed(THIRD_DIR / e["dir"])
        if not _ok:
            _first = _blockers[0] if _blockers else ("", "")
            stats["skipped"].append(
                (e["dir"], "audit_blocked: %s（%s）" % _first))
            continue
        if _warns:
            stats.setdefault("warnings", []).append(
                (e["dir"], len(_warns), _warns[0][0]))
        # v2 manifest：aliases/keywords/examples/when_to_use 会一起进工具索引。
        try:
            manifests = {m.name: m for m in load_plugin(THIRD_DIR / e["dir"])}
        except Exception:
            manifests = {}
        for t in e["tools"]:
            name = str(t.get("name") or "").strip()
            handler = _resolve(t.get("handler") or "")
            if not name or handler is None:
                stats["skipped"].append((e["dir"], "tool 缺少 name/handler: %s" % name))
                continue
            manifest = manifests.get(name)
            if manifest is not None:
                spec = to_openai_spec(manifest)
                scope = tuple(manifest.scope)
            else:
                spec = {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": str(t.get("description") or e["description"])[:200],
                        "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
                scope = tuple(t.get("scope") or ("private", "group"))
            try:
                llm.register_tool(spec, handler,
                                  scope=scope,
                                  hold=bool(t.get("hold", True)),
                                  manifest=manifest)
                # 同步进 ToolRegistry：tools_for 的排序入口统一走 registry。
                if manifest is not None:
                    try:
                        from .tooling.registry import registry as _tool_registry
                        _tool_registry.register(manifest, replace=True)
                    except Exception:
                        pass
                stats["tools"] += 1
            except Exception as ex:
                stats["skipped"].append((e["dir"], "%s: %s" % (type(ex).__name__, ex)))
    return stats


RISK_PATTERNS = (
    (r"\bsubprocess\b", "调用 subprocess"),
    (r"\bctypes\b", "调用 ctypes"),
    (r"\bsocket\b", "直接使用 socket"),
    (r"https?://[^\s\"']+", "外联地址"),
)
BLOCK_PREFIX = "[BLOCK] "
WARN_PREFIX = "[WARN] "
# 这些是「一行就能拿 shell / 执行任意代码」的高危点，默认直接拒绝加载。
# subprocess / 外联只告警：现有很多正常插件（steam_judger、petpet）确实要用。
_CRITICAL_CALLS = {"eval", "exec"}
_CRITICAL_ATTRS = {
    ("os", "system"): "调用 os.system",
    ("pickle", "loads"): "反序列化 pickle.loads",
    ("marshal", "loads"): "反序列化 marshal.loads",
}


def _audit_mode() -> str:
    """block=高危拒绝；warn=只告警（给排障/临时兼容用）。"""
    try:
        from core import tuning
        v = tuning.raw("PLUGIN_AUDIT_MODE")
    except Exception:
        v = os.getenv("PLUGIN_AUDIT_MODE", "block")
    return (str(v or "block")).strip().lower()


def _critical_ast(f: Path) -> list:
    """AST 扫高危调用；避免把 model.eval() 这种属性调用误判成 eval()。"""
    out = []
    try:
        tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        # 解析失败时退化成「前面不是点/标识符」的 eval/exec 正则。
        try:
            lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return out
        for i, line in enumerate(lines, 1):
            if re.search(r"(?<![.\w])(eval|exec)\s*\(", line):
                out.append(("使用 %s" % re.search(
                    r"(?<![.\w])(eval|exec)\s*\(", line).group(1),
                    "%s:%d" % (f.name, i)))
            if re.search(r"\bos\.system\s*\(", line):
                out.append(("调用 os.system", "%s:%d" % (f.name, i)))
        return out
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if isinstance(fn, ast.Name) and fn.id in _CRITICAL_CALLS:
            out.append(("使用 %s" % fn.id,
                        "%s:%d" % (f.name, getattr(node, "lineno", 0))))
        elif isinstance(fn, ast.Attribute):
            base = fn.value
            if isinstance(base, ast.Name):
                why = _CRITICAL_ATTRS.get((base.id, fn.attr))
                if why:
                    out.append((why, "%s:%d" % (
                        f.name, getattr(node, "lineno", 0))))
    return out


def audit_plugin(path: Path) -> list:
    """安装/加载前静态扫描，返回 [(风险, 文件:行)]。

    why 以 `[BLOCK]` 开头的是高危；`[WARN]` 开头的是需要人工确认但
    不阻断（subprocess / 外联）。不执行插件代码。
    """
    out = []
    p = Path(path)
    if not p.exists():
        return out
    for f in p.rglob("*.py"):
        if "__pycache__" in f.parts:
            continue
        for why, where in _critical_ast(f):
            out.append((BLOCK_PREFIX + why, where))
        try:
            lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        for i, line in enumerate(lines, 1):
            for pat, why in RISK_PATTERNS:
                if re.search(pat, line):
                    out.append((WARN_PREFIX + why, "%s:%d" % (f.name, i)))
    return out


def audit_blockers(path: Path) -> list:
    return [x for x in audit_plugin(path) if x[0].startswith(BLOCK_PREFIX)]


def audit_allowed(path: Path) -> tuple[bool, list, list]:
    """返回 (是否允许加载, blockers, warnings)。warn 模式不阻断。"""
    findings = audit_plugin(path)
    blockers = [x for x in findings if x[0].startswith(BLOCK_PREFIX)]
    warnings = [x for x in findings if x[0].startswith(WARN_PREFIX)]
    return (not blockers or _audit_mode() == "warn"), blockers, warnings


def status_text() -> str:
    rows = scan()
    lines = ["▍插件商城（plugins/third）共 %d 个" % len(rows)]
    for e in rows:
        flag = "开" if e["enabled"] else "关"
        tools = len(e["tools"])
        lines.append("· [%s] %-26s %s｜tools=%d%s%s" % (
            flag, e["dir"], e["name"][:18], tools,
            "" if e["has_upstream"] else "｜⚠️无UPSTREAM",
            "" if e["has_license"] else "｜⚠️无LICENSE"))
    return "\n".join(lines)
