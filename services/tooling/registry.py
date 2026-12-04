# services/tooling/registry.py
"""工具注册表 + 动态检索。

职责：
  · 收 ToolManifest
  · 校验
  · 生成 OpenAI tools schema
  · 按 query 检索
  · 通过 gateway 执行

不直接改 llm.TOOLS_SPEC；需要接旧链路时由 adapter/桥接层同步。
"""
from __future__ import annotations

from pathlib import Path

from .. import tool_index
from ..contracts import ToolContext, ToolManifest, ToolResult
from .gateway import execute
from .manifest import load_plugin, to_openai_spec, validate


class ToolRegistry:
    def __init__(self) -> None:
        self._items: dict[str, ToolManifest] = {}

    def register(self, manifest: ToolManifest, *, replace: bool = False) -> None:
        errs = validate(manifest)
        if errs:
            raise ValueError(f"{manifest.name} 不合法：{'; '.join(errs)}")
        if manifest.name in self._items and not replace:
            raise ValueError(f"tool 已注册：{manifest.name}")
        self._items[manifest.name] = manifest

    def unregister(self, name: str) -> None:
        self._items.pop(str(name or ""), None)

    def get(self, name: str) -> ToolManifest | None:
        return self._items.get(str(name or ""))

    def all(self) -> list[ToolManifest]:
        return list(self._items.values())

    def specs(self) -> list[dict]:
        return [to_openai_spec(m) for m in self._items.values()]

    def load_dir(self, root: str | Path = "plugins/third") -> dict:
        """扫描目录并注册；返回统计，不因单个插件失败而中断。"""
        base = Path(root)
        stats = {"plugins": 0, "tools": 0, "skipped": []}
        if not base.exists():
            return stats
        for p in sorted(base.iterdir()):
            if not p.is_dir() or p.name.startswith(("_", ".")):
                continue
            stats["plugins"] += 1
            for m in load_plugin(p):
                try:
                    self.register(m)
                    stats["tools"] += 1
                except Exception as e:
                    stats["skipped"].append((p.name, m.name, str(e)))
        return stats

    def search(self, query: str, kind: str = "", limit: int = 0) -> list[ToolManifest]:
        items = self.all()
        if not items:
            return []
        q = str(query or "").strip()
        if not q:
            return items[:limit] if limit else items
        specs = [(i, to_openai_spec(m)) for i, m in enumerate(items)]
        ranked, _src = self.rank_specs(specs, q, kind,
                                       corpus=[s for _, s in specs])
        out = [items[i] for i, _spec, _score in ranked]
        return out[:limit] if limit else out

    def rank_specs(self, items: list, query: str, kind: str = "",
                   corpus=None) -> tuple:
        """给 `llm.tools_for` 用的统一排序入口。

        items：[(原序, OpenAI spec)]，来自 llm.TOOLS_SPEC 过滤后的候选。
        走同一份 tool_index，所以和旧链路排序一致；区别是入口收在
        ToolRegistry 里，后续要加 lane/成本/权限权重只改这里。
        """
        return tool_index.search(items, query, kind, corpus=corpus)

    def rank_candidates(self, items: list, query: str, kind: str = "",
                        corpus=None) -> tuple:
        """带明细的候选排序；不改变 rank_specs 的旧返回结构。"""
        return tool_index.search_scored(items, query, kind, corpus=corpus)

    async def call(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        m = self.get(name)
        if m is None:
            return ToolResult(
                status="failed",
                summary=f"没有这个工具：{name}",
                error="unknown_tool",
            )
        allowed = ctx.extras.get("allowed_tools") if isinstance(ctx.extras, dict) else None
        if allowed and name not in set(allowed):
            return ToolResult(
                status="rejected",
                summary=f"工具未授权：{name}",
                error="not_allowed",
            )
        perm = str(getattr(m, "permission", "safe") or "safe").strip().lower()
        if perm == "owner":
            try:
                from .. import access
                if not access.is_owner(str(ctx.speaker_id or "")):
                    return ToolResult(
                        status="rejected",
                        summary=f"「{name}」需要主人权限",
                        error="owner_only",
                    )
            except Exception:
                return ToolResult(
                    status="rejected",
                    summary=f"「{name}」主人校验失败",
                    error="owner_check_failed",
                )
        elif perm == "confirm":
            # 真正的确认在 llm._run_tool_calls / ask_user 里；这里兜底拒绝，
            # 避免任何旁路（portable / 直接 registry.call）绕过确认。
            return ToolResult(
                status="rejected",
                summary=f"「{name}」需要用户确认，当前入口未完成确认",
                error="confirm_required",
            )
        elif perm != "safe":
            return ToolResult(
                status="rejected",
                summary=f"「{name}」permission={perm} 未授权",
                error="unknown_permission",
            )
        return await execute(m, dict(args or {}), ctx)


registry = ToolRegistry()
