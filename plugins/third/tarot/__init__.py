"""塔罗牌插件（元数据）：抽一张大阿卡纳，正/反位随机，每人每天一张。

⚠️ 这里**故意不写任何 import 和 matcher**。
   工具实现放在 `services/tarot_tool.py`，由 `plugin.toml` 的
   `handler = "services.tarot_tool:draw"` 指定。

   原因（2026-11-22 真机事故）：`plugin_registry.register_all()` 会在 chat 插件
   import 时就解析 handler；如果 handler 指向本包，`plugins.third.tarot`
   会被提前导入，之后 `nonebot.load_plugins("plugins/third")` 会抛
   `RuntimeError: Module plugins.third.tarot is not loaded as a plugin!`
"""
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="tarot",
    description="塔罗牌：22 张大阿卡纳，正/反位随机，每人每天一张",
    usage="由角色扮演模型按需调用（function calling 工具 `tarot_draw`）。"
          "直接说「塔罗牌」「抽张塔罗」即可；牌面图在 data/tarot/MajorArcana/。",
    type="application",
    supported_adapters={"~onebot.v11"},
)
