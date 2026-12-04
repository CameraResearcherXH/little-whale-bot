import os

import nonebot
from nonebot import logger
from nonebot.adapters.onebot.v11 import Adapter
from pathlib import Path

# 初始化 NoneBot
nonebot.init()

# 注册 OneBot V11 适配器
driver = nonebot.get_driver()
driver.register_adapter(Adapter)

# 诊断：nonebot 的依赖解析跑在 anyio TaskGroup 里，依赖抛的异常会被包成
#   ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)
# 且子异常细节会被 nonebot 的 catch() 吃掉，日志里看不出根因。
# 这里挂个观测层，出错时把内层异常 + 依赖函数名打出来（DEP_TRACE=0 可关）。
from services.dep_trace import install as _install_dep_trace

_install_dep_trace()

# 启动期配置体检：白名单为空 / 回复长度被配成 1000 / TTS 与算力机开关矛盾
# 这类「配了但没生效」的问题，只在启动日志里显眼地报一次（不阻断启动）。
from services.env_guard import check as _env_check

_env_check()

from services.config import NODE_COMPUTE, CODE_AGENT

# 加载自研插件（NoneBot 只扫一层，不递归子目录）。
# 2026-12-02：画图/翻唱改成「能力开关」：
#   · 走 node（NODE_DRAW/NODE_COVER=1）→ 加载；
#   · 走本地且配好了本地后端（LOCAL_COMFY_URL / LOCAL_COVER_CMD）→ 也加载；
#   · 走本地但没配 → 跳过，让 plugins/third 里的现成插件接管同名指令。
from services import capabilities as _caps

_SKIP_WHEN_NO_NODE = set()
if not _caps.use_node("draw"):
    from services import local_draw as _ld0
    if not _ld0.enabled():
        _SKIP_WHEN_NO_NODE.add("draw")
if not _caps.use_node("cover"):
    from services import local_cover as _lc0
    if not _lc0.enabled():
        _SKIP_WHEN_NO_NODE.add("song_cover")
# CODE_AGENT=harness 时，self_tools（自己写 Python 工具）整个不加载
_SKIP_ALWAYS = {"self_tools"} if CODE_AGENT == "harness" else set()
_PLUGIN_DIR = Path("plugins")
for _p in sorted(_PLUGIN_DIR.iterdir()):
    if not _p.is_dir() or _p.name == "third" or _p.name.startswith((".", "_")):
        continue
    if not (_p / "__init__.py").exists():
        continue
    if _p.name in _SKIP_WHEN_NO_NODE:
        logger.info(
            f"[BOOT] 本地后端未就绪 → 跳过 plugins/{_p.name}"
            f"（交给 plugins/third 的本机插件）")
        continue
    if _p.name in _SKIP_ALWAYS:
        logger.info(f"[BOOT] CODE_AGENT={CODE_AGENT} → 跳过 plugins/{_p.name}")
        continue
    nonebot.load_plugin(f"plugins.{_p.name}")

# 加载第三方插件：plugins/third/ 是单独的三方口，
# 和自研插件物理隔离 —— 以后开源时 3rd 那部分能一眼区分归属。
# 注意：目录名必须是合法包名（不能带 - 和 .），否则 import 会直接失败。
#
# 安全：不再 load_plugins 整个目录。默认只加载下面这份显式信任清单；
# 新放进 plugins/third/ 的目录不会自动 import，必须显式加进
# PLUGIN_TRUSTED_DIRS 才会加载。
def _boot_env(key: str, default: str = "") -> str:
    v = os.getenv(key)
    if v is not None and str(v).strip() != "":
        return str(v)
    try:
        v = getattr(nonebot.get_driver().config, key.lower(), None)
        if v is not None and str(v).strip() != "":
            return str(v)
    except Exception:
        pass
    return default


_THIRD_TRUSTED = {
    x.strip() for x in _boot_env("PLUGIN_TRUSTED_DIRS", "").split(",")
    if x.strip()
}
if not _THIRD_TRUSTED:
    _THIRD_TRUSTED = {
        "bittorrents", "girls_2d", "gspanel", "jinriyunshi",
        "nonebot_plugin_rollpig_plus", "petpet", "picsearch",
        "pixivrank_search", "steam_judger", "tarot",
    }
_THIRD_DIR = Path("plugins") / "third"
_AUDIT_MODE = _boot_env("PLUGIN_AUDIT_MODE", "block").strip().lower()
try:
    from services.plugin_registry import audit_plugin as _audit_plugin
except Exception:  # 扫描器坏了不能把整个 bot 拖死
    _audit_plugin = None
for _p in sorted(_THIRD_DIR.iterdir()):
    if not _p.is_dir() or _p.name.startswith((".", "_")):
        continue
    if not (_p / "__init__.py").exists():
        continue
    if _p.name not in _THIRD_TRUSTED:
        logger.warning(
            f"[BOOT] third 插件未信任 → 跳过 plugins/third/{_p.name}"
            f"（要加载请写 PLUGIN_TRUSTED_DIRS）")
        continue
    if _audit_plugin is not None:
        _findings = _audit_plugin(_p)
        _blockers = [x for x in _findings if x[0].startswith("[BLOCK]")]
        _warns = [x for x in _findings if x[0].startswith("[WARN]")]
        if _warns:
            logger.warning(
                f"[BOOT] third 插件静态风险 {len(_warns)} 处 "
                f"plugins/third/{_p.name}：{_warns[0][0]}（{_warns[0][1]}）")
        if _blockers and _AUDIT_MODE != "warn":
            logger.error(
                f"[BOOT] third 插件静态扫描拒绝 → 跳过 plugins/third/{_p.name}："
                f"{_blockers[0][0]}（{_blockers[0][1]}）")
            continue
    try:
        nonebot.load_plugin(f"plugins.third.{_p.name}")
    except Exception as e:
        logger.error(
            f"[BOOT] third 插件加载失败 plugins/third/{_p.name}: "
            f"{type(e).__name__}: {e}")

if __name__ == "__main__":
    nonebot.run()
