# plugins/ide/__init__.py
"""IDE 接管开关（2026-12-05）。

    /接管             看状态
    /接管 开          回复改由 IDE（harness）写
    /接管 关          回复改回 API
    /接管 试 <一句话>  拿这句话试跑一次接管，看 IDE 会怎么回（不会真的发出去）

只有主人能用。开关状态存 `data/ide_takeover.json`，切完立刻生效，不用重启。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from nonebot import get_driver, on_command, logger
from nonebot.adapters.onebot.v11 import Bot, MessageEvent
from nonebot.params import CommandArg

from services import ide_takeover
from services.access import is_owner

_ide = on_command("接管", aliases={"ide"}, priority=4, block=True)

# ---------- 给她（IDE）用的工具口 ----------
# auraBot 的做法是 `ctx.get('tools').register(...)` 把工具注册进 DSH 进程，
# IDE 里能直接 function call。我们在**另一个进程**里，注册不进去，
# 所以开一条本地 HTTP：清单 GET /ide/tools，执行 POST /ide/tool，都要 token。
# 没配 IDE_TOOL_TOKEN 就不挂路由（默认等于没开）。
_router = APIRouter()


def _tool_token() -> str:
    return str(os.getenv("IDE_TOOL_TOKEN", "") or "").strip()


def _authed(req: Request) -> bool:
    tk = _tool_token()
    if not tk:
        return False
    auth = str(req.headers.get("authorization") or "")
    given = auth[7:].strip() if auth.lower().startswith("bearer ") else \
        str(req.headers.get("x-ide-token") or "")
    return given == tk


@_router.get("/ide/tools")
async def _list_tools(request: Request):
    if not _authed(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    try:
        from services.tooling.registry import registry
        items = []
        for m in registry.all():
            items.append({
                "name": getattr(m, "name", ""),
                "desc": str(getattr(m, "description", "") or "")[:120],
            })
        return {"ok": True, "count": len(items), "tools": items}
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@_router.post("/ide/tool")
async def _call_tool(request: Request):
    if not _authed(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = str(body.get("name") or "").strip()
    args = body.get("args") or {}
    if not name:
        return JSONResponse({"ok": False, "error": "name 不能空"}, status_code=400)
    try:
        from services import llm as llm_mod
        # 工具执行要一点上下文（谁在说话）；没给就空着，需要 bot/event 的会自己报错
        llm_mod.TOOL_CTX.update({
            "speaker_qq": str(body.get("speaker_qq") or ""),
            "speaker_name": str(body.get("speaker_name") or ""),
            "text": str(body.get("text") or ""),
        })
        out = await llm_mod._registry_call(name, args if isinstance(args, dict) else {})
    except Exception as e:
        logger.warning(f"[IDE] 工具 {name} 执行失败: {type(e).__name__}: {e}")
        return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"},
                            status_code=500)
    if out is None:
        return JSONResponse({"ok": False, "error": f"没有这个工具：{name}"},
                            status_code=404)
    return {"ok": True, "result": out if isinstance(out, (dict, list)) else str(out)}


if _tool_token():
    try:
        get_driver().server_app.include_router(_router)
        logger.info("[IDE] 工具口已挂：GET /ide/tools ｜ POST /ide/tool")
    except Exception as e:
        logger.warning(f"[IDE] 工具口挂载失败: {type(e).__name__}: {e}")
else:
    logger.debug("[IDE] 没配 IDE_TOOL_TOKEN，工具口不挂")

_ON = ("开", "on", "开启", "打开", "1", "true", "是")
_OFF = ("关", "off", "关闭", "关掉", "0", "false", "否")


@_ide.handle()
async def _(bot: Bot, event: MessageEvent, arg=CommandArg()):
    uid = str(getattr(event, "user_id", "") or "")
    if not is_owner(uid):
        await _ide.finish("这个只有主人能切。")
    q = str(arg or "").strip()
    low = q.lower()

    if not q or low in ("状态", "status"):
        await _ide.finish(ide_takeover.status())

    if low in _ON:
        ide_takeover.set_enabled(True, by=uid)
        await _ide.finish("🧠 接管已开：之后这条回复由 IDE 写。\n"
                          "（IDE 失败/超时会自动回退 API）")
    if low in _OFF:
        ide_takeover.set_enabled(False, by=uid)
        await _ide.finish("💬 接管已关：回复改回走 API。")

    if low.startswith(("试", "test")):
        probe = q[1:].strip() if low.startswith("试") else q[4:].strip()
        if not probe:
            await _ide.finish("用法：/接管 试 你好呀")
        gid = str(getattr(event, "group_id", "") or "")
        key = f"group_{gid}#{uid}" if gid else f"private_{uid}"
        try:
            _sender = getattr(event, "sender", None)
            _name = str(getattr(_sender, "card", "") or
                        getattr(_sender, "nickname", "") or uid)
        except Exception:
            _name = uid
        _prev = ide_takeover.enabled()
        ide_takeover.set_enabled(True, by=uid)   # 试跑要临时打开
        try:
            out = await ide_takeover.take_reply(
                key, probe, speaker_qq=uid, speaker_name=_name, gid=gid)
        finally:
            ide_takeover.set_enabled(_prev, by=uid)
        await _ide.finish(f"试跑结果：{out}" if out
                          else "没接住（IDE 没输出或超时），已还原开关。")

    await _ide.finish("用法：/接管 ｜ /接管 开 ｜ /接管 关 ｜ /接管 试 <一句话>")


logger.debug("[IDE] 接管开关命令已注册")
