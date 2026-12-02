"""塔罗牌今日总结：`/塔罗总结`。

用户 2026-12-02：
  「塔罗牌功能加个今天抽了多少张塔罗牌，可以看一下总结。
    谁抽到了什么，运势怎么样，图片就不用显示了防止消息过长。一行一个人这样。」

数据源是 `services/tarot_tool.py` 的 `data/tarot/daily.json`（每天重置）。
这里只发文字、不发牌面图，避免刷屏。
"""
from nonebot import on_command
from nonebot.adapters.onebot.v11 import MessageEvent

tarot_today = on_command(
    "塔罗总结", aliases={"今日塔罗", "塔罗今日"},
    priority=5, block=True,
)


@tarot_today.handle()
async def _(event: MessageEvent):
    from services import tarot_tool

    data = tarot_tool.today_summary(limit=20)
    rows = data.get("rows") or []
    if not rows:
        await tarot_today.finish("今天还没人抽塔罗牌。")
    lines = [f"▍今日塔罗（{data['date']}，共 {data['total']} 人）"]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"{i}. {r['name']}：{r['position']}「{r['card']}」｜{r['luck']}")
    if data["total"] > len(rows):
        lines.append(f"…还有 {data['total'] - len(rows)} 人没列出")
    await tarot_today.finish("\n".join(lines))
