# services/tooling/manifest.py
"""plugin.toml v2 -> ToolManifest。

只做声明解析，不执行插件、不改注册表。
现有 plugins/third 的 plugin.toml 仍然兼容：
  · 没写 lane 默认 action
  · 没写 kind 默认 python
  · 没写 timeout_ms 默认 8000
  · 没写 aliases/keywords/examples 时用 description 兜底
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..contracts import ToolManifest

try:
    import tomllib
except Exception:  # Python < 3.11
    try:
        import tomli as tomllib  # type: ignore
    except Exception:
        tomllib = None  # type: ignore


def _as_tuple(v) -> tuple:
    if v is None:
        return ()
    if isinstance(v, str):
        return (v,)
    try:
        return tuple(str(x) for x in v if str(x).strip())
    except Exception:
        return ()


def _as_scope(v) -> tuple[str, ...]:
    out = _as_tuple(v)
    return out or ("private", "group")


def load_plugin(path: str | Path) -> list[ToolManifest]:
    """读一个插件目录的 plugin.toml；没有/坏了返回空列表。"""
    p = Path(path)
    f = p / "plugin.toml"
    if tomllib is None or not f.exists():
        return []
    try:
        conf = tomllib.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return []
    plugin = conf.get("plugin") or {}
    pname = str(plugin.get("name") or p.name)
    pver = str(plugin.get("version") or "")
    out: list[ToolManifest] = []
    for t in (conf.get("tools") or []):
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "").strip()
        if not name:
            continue
        desc = str(t.get("description") or plugin.get("description") or "").strip()
        out.append(ToolManifest(
            name=name,
            description=desc,
            parameters=t.get("parameters") or {"type": "object", "properties": {}},
            lane=str(t.get("lane") or "action"),  # type: ignore[arg-type]
            kind=str(t.get("kind") or "python"),  # type: ignore[arg-type]
            handler=str(t.get("handler") or ""),
            endpoint=str(t.get("endpoint") or ""),
            scope=_as_scope(t.get("scope")),
            side_effect=bool(t.get("side_effect", False)),
            timeout_ms=int(t.get("timeout_ms") or 8000),
            permission=str(t.get("permission") or t.get("level") or "safe"),
            version=str(t.get("version") or pver or "1"),
            aliases=_as_tuple(t.get("aliases")),
            keywords=_as_tuple(t.get("keywords")),
            examples=_as_tuple(t.get("examples")),
            when_to_use=str(t.get("when_to_use") or ""),
            when_not_to_use=str(t.get("when_not_to_use") or ""),
            returns=str(t.get("returns") or "observation"),
            sandbox=bool(t.get("sandbox", False)),
        ))
    return out


def scan(root: str | Path = "plugins/third") -> list[ToolManifest]:
    """扫描目录下所有插件的 manifest；不执行任何插件代码。"""
    base = Path(root)
    if not base.exists():
        return []
    out: list[ToolManifest] = []
    for p in sorted(base.iterdir()):
        if not p.is_dir() or p.name.startswith(("_", ".")):
            continue
        out.extend(load_plugin(p))
    return out


def to_openai_spec(m: ToolManifest) -> dict:
    """ToolManifest -> OpenAI tools schema（只给模型看的部分）。

    额外带 `_alias` / `_keywords` / `_examples`，现有 services.tool_index
    会直接拿这些字段做检索；不带的话 aliases 等于白写。
    """
    spec = {
        "type": "function",
        "function": {
            "name": m.name,
            "description": _description(m),
            "parameters": m.parameters,
        },
    }
    if m.aliases:
        spec["_alias"] = " ".join(m.aliases)
    if m.keywords:
        spec["_keywords"] = " ".join(m.keywords)
    if m.examples:
        spec["_examples"] = " ".join(m.examples)
    spec["_lane"] = m.lane
    spec["_side_effect"] = bool(m.side_effect)
    return spec


def _description(m: ToolManifest) -> str:
    parts = [m.description]
    if m.when_to_use:
        parts.append(f"什么时候用：{m.when_to_use}")
    if m.when_not_to_use:
        parts.append(f"什么时候不用：{m.when_not_to_use}")
    if m.examples:
        parts.append("例子：" + "；".join(m.examples[:3]))
    return "\n".join(x for x in parts if x)[:1200]


def validate(m: ToolManifest) -> list[str]:
    """返回问题列表；空列表表示通过。"""
    errs = []
    if not m.name:
        errs.append("name 为空")
    if not m.description:
        errs.append("description 为空")
    if m.kind == "python" and not m.handler:
        errs.append("python 工具缺少 handler")
    if m.kind in ("http", "mcp") and not m.endpoint:
        errs.append(f"{m.kind} 工具缺少 endpoint")
    if m.kind not in ("python", "http", "mcp"):
        errs.append(f"未知 kind：{m.kind}")
    if m.lane not in ("action", "knowledge", "media", "protocol"):
        errs.append(f"未知 lane：{m.lane}")
    if not isinstance(m.parameters, dict) or m.parameters.get("type") != "object":
        errs.append("parameters 必须是 object schema")
    return errs


def validate_all(items: Iterable[ToolManifest]) -> list[tuple[str, list[str]]]:
    out = []
    for m in items:
        errs = validate(m)
        if errs:
            out.append((m.name, errs))
    return out
