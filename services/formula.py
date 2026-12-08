"""formula.py —— LaTeX 公式 → PNG 图片。

2026-12-07 用户：数学公式用文字发出去很难看（集合、积分、矩阵、分段函数）。
需求：解说用文字，公式渲染成图片发出去；渲染失败要能告诉她「格式哪里不对」，
她改完再试。

两条渲染路径：
  ① CodeCogs 在线渲染（`latex.codecogs.com`，支持 amsmath 大部分语法）
  ② matplotlib mathtext 本地兜底（离线、语法子集小，但没网也能出图）

注意：以前用的 Google Image Charts（chart.googleapis.com）2024 年已下线，
直接请求是 404，见 services/usage_chart.py 的注释。
"""

import re
import time
import urllib.parse
from pathlib import Path

import httpx
from nonebot import logger

OUT_DIR = Path("data/formula")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
_MAX_LEN = 1800          # 太长的公式在线服务会拒


def clean(latex: str) -> str:
    """去掉 $$ / $ / \\[ \\] / \\( \\) 包裹和行首行尾空白。"""
    t = str(latex or "").strip()
    t = re.sub(r"^\s*\$\$?", "", t)
    t = re.sub(r"\$\$?\s*$", "", t)
    t = re.sub(r"^\\\[|\\\]$", "", t).strip()
    t = re.sub(r"^\\\(|\\\)$", "", t).strip()
    return t


async def _codecogs(latex: str, out: Path) -> str:
    """在线渲染；成功返回 ""，失败返回原因。"""
    # 2026-12-07 真机：`\bg_white` 在 png.image 里不被识别，被当成公式排版出来
    # （图上开头多了「\bg_white」几个斜体字）。这里只用 \dpi，背景在下面用 PIL 补白。
    url = ("https://latex.codecogs.com/png.image?"
           + urllib.parse.quote(r"\dpi{200}" + " " + latex, safe=""))
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": _UA}) as c:
            r = await c.get(url)
        ctype = str(r.headers.get("content-type") or "")
        if r.status_code != 200:
            return f"在线渲染 HTTP {r.status_code}"
        if "image" not in ctype:
            # CodeCogs 语法错误时返回的是 HTML 错误页
            return "在线渲染拒绝了这段 LaTeX（多半是语法不合法）"
        if len(r.content) < 300:
            return "在线渲染返回的图是空的"
        _pad_white(r.content, out)
        return ""
    except Exception as e:
        return f"在线渲染失败：{type(e).__name__}"


def _pad_white(data: bytes, out: Path, pad: int = 14) -> None:
    """给渲染结果加白底 + 留白。

    CodeCogs 返回的是透明背景、而且贴边裁切 —— QQ 里透明会被当黑底，
    分式的下伸部（μ、ν、g）看着像被截断。这里贴到白画布上再留一圈边。
    """
    try:
        import io

        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        w, h = im.size
        canvas = Image.new("RGBA", (w + pad * 2, h + pad * 2), (255, 255, 255, 255))
        canvas.alpha_composite(im, (pad, pad))
        canvas.convert("RGB").save(out, "PNG")
    except Exception as e:
        logger.debug(f"[FORMULA] 补白失败，用原图: {type(e).__name__}: {e}")
        out.write_bytes(data)


def _matplotlib(latex: str, out: Path) -> str:
    """本地兜底；成功返回 ""，失败返回原因（mathtext 只支持语法子集）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:
        return f"本地渲染不可用：{type(e).__name__}"
    try:
        fig = plt.figure(figsize=(0.01, 0.01))
        fig.text(0, 0, f"${latex}$", fontsize=18, color="black")
        fig.savefig(out, dpi=200, bbox_inches="tight",
                    pad_inches=0.25, transparent=False, facecolor="white")
        plt.close(fig)
        if out.exists() and out.stat().st_size > 300:
            return ""
        return "本地渲染出来是空图"
    except Exception as e:
        try:
            plt.close("all")
        except Exception:
            pass
        return f"本地渲染失败：{type(e).__name__}: {str(e)[:80]}"


def _precheck(t: str) -> str:
    """渲染前的低成本语法检查。

    CodeCogs 很宽容：`\\frac{a}{b` 这种缺右括号的它也会画一张歪图出来，
    看上去「成功」了，实际发出去是错的。这里先把明显错误拦下来。
    """
    lb, rb = t.count("{"), t.count("}")
    if lb != rb:
        return f"花括号不配对（左 {lb} 个 / 右 {rb} 个）"
    begins = re.findall(r"\\begin\{([A-Za-z*]+)\}", t)
    ends = re.findall(r"\\end\{([A-Za-z*]+)\}", t)
    if sorted(begins) != sorted(ends):
        return f"\\begin / \\end 不配对（begin={begins} end={ends}）"
    if re.search(r"\\[A-Za-z]+\s*$", t.strip()):
        return "末尾有个孤立的命令，没写参数"
    nl = len(re.findall(r"\\left(?![a-zA-Z])", t))
    nr = len(re.findall(r"\\right(?![a-zA-Z])", t))
    if nl != nr:
        return f"\\left / \\right 不配对（{nl} / {nr}）"
    return ""


async def render(latex: str) -> tuple:
    """LaTeX → (图片路径 | None, 错误说明)。

    错误说明会原样回给模型，让她知道该改哪儿（语法/括号/环境）。
    """
    src = clean(latex)
    if not src:
        return None, "公式是空的，给我一段 LaTeX（比如 \\frac{a}{b}）"
    if len(src) > _MAX_LEN:
        return None, f"公式太长（{len(src)} 字），拆成几步分别渲染"

    bad = _precheck(src)
    if bad:
        logger.info(f"[FORMULA] 预检不通过：{bad}")
        return None, bad + "。改好再发我。"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"f_{int(time.time() * 1000) % 10**10}.png"

    err1 = await _codecogs(src, out)
    if not err1 and out.exists():
        logger.info(f"[FORMULA] 在线渲染成功 {out.name}（{len(src)} 字）")
        return out, ""

    err2 = _matplotlib(src, out)
    if not err2 and out.exists():
        logger.info(f"[FORMULA] 本地兜底渲染成功 {out.name}（在线：{err1}）")
        return out, ""

    try:
        out.unlink(missing_ok=True)
    except Exception:
        pass
    logger.warning(f"[FORMULA] 两种渲染都失败｜{err1}｜{err2}")
    return None, (f"{err1}；{err2}。常见原因：花括号不配对、用了不支持的环境"
                  "（如 align 要写成 aligned）、中文没放进 \\text{}、"
                  "多行公式要用 \\begin{cases} / \\begin{aligned}")


def hint_for_error() -> str:
    return ("把公式改写成**标准 LaTeX 子集**再试：只用 \\frac \\sqrt ^ _ "
            "\\sum \\int \\left( \\right) \\begin{cases} \\begin{aligned}；"
            "中文放进 \\text{}；不要用 $$ 包裹；不要把整段讲解写进公式。")
