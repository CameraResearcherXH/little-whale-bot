"""塔罗今日总结卡片：HTML → PNG（Google Material 风格）。

用户 2026-12-02：
  「把文字输出改成 google 卡片渲染」——
  白底、16px 圆角、双层阴影、蓝色正位/红色逆位胶囊，一行一个人。
"""
from __future__ import annotations

import html as _html
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger(__name__)

CARD_DIR = Path("data") / "tarot" / "cards"

# 容器里装的是文泉驿；浏览器没有 Roboto 也能正常回退
_FONT = ('"WenQuanYi Micro Hei","Noto Sans CJK SC","Noto Sans SC",'
         'Roboto,"Microsoft YaHei",sans-serif')


def _esc(v) -> str:
    return _html.escape(str(v or ""), quote=True)


def _build_html(date: str, total: int, rows: list) -> str:
    items = []
    for i, r in enumerate(rows, 1):
        pos = str(r.get("position") or "")
        cls = "up" if pos == "正位" else "rev"
        items.append(
            '<div class="row">'
            f'<div class="idx">{i}</div>'
            f'<div class="who">{_esc(r.get("name"))}</div>'
            f'<div class="cname"><span class="pos {cls}">{_esc(pos)}</span>'
            f'{_esc(r.get("card"))}</div>'
            f'<div class="luck">{_esc(r.get("luck"))}</div>'
            '</div>')
    more = (f'<div class="more">还有 {total - len(rows)} 人没列出</div>'
            if total > len(rows) else "")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<style>
  *{{margin:0;padding:0;box-sizing:border-box}}
  body{{background:#f1f3f4;font-family:{_FONT};padding:22px}}
  .sheet{{width:700px;background:#fff;border-radius:16px;overflow:hidden;
          box-shadow:0 1px 3px rgba(60,64,67,.30),
                     0 4px 8px 3px rgba(60,64,67,.15)}}
  .hd{{padding:22px 26px 16px;border-bottom:1px solid #e8eaed}}
  .title{{font-size:23px;font-weight:600;color:#202124;letter-spacing:.3px}}
  .sub{{margin-top:6px;font-size:13px;color:#5f6368}}
  .row{{display:flex;align-items:center;padding:13px 26px;
        border-bottom:1px solid #f1f3f4}}
  .row:last-of-type{{border-bottom:none}}
  .idx{{width:26px;font-size:13px;color:#9aa0a6;
        font-variant-numeric:tabular-nums}}
  .who{{width:150px;font-size:15px;font-weight:500;color:#202124;
        white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
  .cname{{width:180px;font-size:15px;color:#3c4043;white-space:nowrap}}
  .pos{{display:inline-block;font-size:11px;padding:2px 7px;border-radius:9px;
        margin-right:7px;vertical-align:1px}}
  .up{{background:#e8f0fe;color:#1a73e8}}
  .rev{{background:#fce8e6;color:#c5221f}}
  .luck{{flex:1;font-size:13px;color:#5f6368;line-height:1.45}}
  .more{{padding:12px 26px;font-size:12px;color:#80868b;background:#fafafa}}
</style></head><body><div class="sheet">
  <div class="hd"><div class="title">今日塔罗</div>
    <div class="sub">{_esc(date)} · 共 {total} 人</div></div>
  {''.join(items)}{more}
</div></body></html>"""


async def render_tarot_card(date: str, total: int, rows: list) -> str:
    """渲染成 PNG，返回文件路径；失败返回 ""（调用方退回文字）。"""
    if not rows:
        return ""
    try:
        from nonebot_plugin_htmlrender import html_to_pic
    except Exception as e:
        logger.warning(f"[TAROT-CARD] htmlrender 不可用: {type(e).__name__}: {e}")
        return ""
    try:
        png = await html_to_pic(
            _build_html(date, total, rows),
            viewport={"width": 760, "height": 200},
            type="png",
            device_scale_factor=2,
            full_page=True,
            screenshot_timeout=20000,
        )
    except Exception as e:
        logger.warning(f"[TAROT-CARD] 渲染失败: {type(e).__name__}: {e}")
        return ""
    try:
        CARD_DIR.mkdir(parents=True, exist_ok=True)
        f = CARD_DIR / f"tarot_{date}_{total}.png"
        f.write_bytes(png)
        return str(f)
    except Exception as e:
        logger.warning(f"[TAROT-CARD] 写文件失败: {type(e).__name__}: {e}")
        return ""
