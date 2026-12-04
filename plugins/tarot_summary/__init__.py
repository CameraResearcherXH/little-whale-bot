"""塔罗牌今日总结：`/塔罗总结`。

用户 2026-12-02：
  「塔罗牌功能加个今天抽了多少张塔罗牌，可以看一下总结。
    谁抽到了什么，运势怎么样，图片就不用显示了防止消息过长。一行一个人这样。」
  「把文字输出改成 google 卡片渲染」——
  现在优先出 Material 风格卡片；渲染失败才退回文字。

数据源是 `services/tarot_tool.py` 的 `data/tarot/daily.json`（每天重置）。
"""
from pathlib import Path

from nonebot import on_command
from nonebot.adapters.onebot.v11 import MessageEvent, MessageSegment

tarot_today = on_command(
    "塔罗总结", aliases={"今日塔罗", "塔罗今日"},
    priority=5, block=True,
)


def _text_summary(data: dict) -> str:
    rows = data.get("rows") or []
    lines = [f"▍今日塔罗（{data['date']}，共 {data['total']} 人）"]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"{i}. {r['name']}：{r['position']}「{r['card']}」｜{r['luck']}")
    if data["total"] > len(rows):
        lines.append(f"…还有 {data['total'] - len(rows)} 人没列出")
    return "\n".join(lines)


@tarot_today.handle()
async def _(event: MessageEvent):
    from services import tarot_card, tarot_tool

    gid = str(getattr(event, "group_id", "") or "")
    data = tarot_tool.today_summary(limit=20, gid=gid)
    rows = data.get("rows") or []
    if not rows:
        await tarot_today.finish("今天还没人抽塔罗牌。")

    # 优先出卡片（Google Material 风格）
    img = await tarot_card.render_tarot_card(data["date"], data["total"], rows)
    if img:
        try:
            await tarot_today.finish(
                MessageSegment.image(f"file://{Path(img).resolve()}"))
        except Exception:
            pass          # 发图失败 → 落到文字兜底
    await tarot_today.finish(_text_summary(data))
