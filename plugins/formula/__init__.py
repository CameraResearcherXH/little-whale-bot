"""formula —— 把 LaTeX 公式渲染成图片发出去。

2026-12-07 用户：数学公式（集合、积分、矩阵、分段函数）用文字发出去很难看。
解法：解说用文字，公式渲染成图片；渲染失败要把错误回给她，让她改格式重试。

两条路：CodeCogs 在线 → matplotlib 本地兜底，都在 services/formula.py。
"""

from nonebot import logger

from services import formula as F
from services import llm as llm_mod


async def _tool_render_formula(args: dict) -> str:
    latex = str(args.get("latex") or "").strip()
    if not latex:
        return "要渲染哪个公式？给我一段 LaTeX。"
    path, err = await F.render(latex)
    if not path:
        # 把失败原因原样回给她 —— 她下一轮会按提示改格式再试
        return f"渲染失败：{err}\n{F.hint_for_error()}"

    if str(args.get("send", True)).lower() not in ("false", "0", "no"):
        bot = llm_mod.TOOL_CTX.get("bot")
        ev = llm_mod.TOOL_CTX.get("event")
        if bot and ev:
            try:
                from nonebot.adapters.onebot.v11 import MessageSegment
                await bot.send(ev, MessageSegment.image(
                    file=f"file://{path.absolute()}"))
                return "公式图已经发出去了；接着用文字讲下一步，别再把公式抄成文字。"
            except Exception as e:
                logger.warning(f"[FORMULA] 发送失败: {type(e).__name__}: {e}")
                return f"图渲染好了但没发出去（{type(e).__name__}）；路径：{path}"
    return f"公式图已生成：{path}（要发就调 send(image='{path}')）"


llm_mod.register_tool(
    {
        "type": "function",
        "function": {
            "name": "render_formula",
            "description": (
                "把一段 LaTeX 公式渲染成图片并直接发到当前会话。"
                "**讲数学题时，公式一律走这个**：解说用文字，公式用图片，"
                "别把 \\frac、\\sum、\\begin{cases} 这种原文抄进正文。"
                "群友自己发来 LaTeX 让你渲染，也调这个。"
                "渲染失败会返回具体原因（括号不配对 / 环境不支持 / 中文没放进 \\text{}），"
                "按提示把公式改标准再调一次，不要放弃也不要改成文字硬凑。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "latex": {"type": "string",
                              "description": "标准 LaTeX，例如 \\frac{a}{b} 或 "
                                             "\\begin{cases} x>0 & 1 \\\\ x\\le 0 & 0 \\end{cases}；"
                                             "不要带 $$ 包裹"},
                    "send": {"type": "boolean",
                             "description": "是否直接发出去，默认 true；只想先看看就填 false"},
                },
                "required": ["latex"],
            },
        },
    },
    _tool_render_formula,
    scope=("private", "group"),
)
