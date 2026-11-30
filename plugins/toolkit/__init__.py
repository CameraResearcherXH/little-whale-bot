# plugins/toolkit/__init__.py
"""媒体/文档工具组：文档阅读、代码分析、数学计算。

用户 2026-11-30：在卡片/语音/图片/视频理解旁边，补上链接访问、文档阅读
（pdf/docx/txt）、代码分析、数学计算。要求「能自己写就先自己写」，不引重依赖：

  · doc_read    —— 本地 data/ 文件或 http(s) 链接；txt/md/csv/json/log/html
                   用 stdlib，docx 用 zipfile + word/document.xml，
                   pdf 有 pypdf 就用，没有就自带 FlateDecode + Tj/TJ 提取，
                   扫描件/坏文件直接说实话（不硬编）。
  · code_analyze —— Python 走 ast（语法/结构/危险调用/可读性），别的语言走文本启发式；
                   只做静态分析，绝不执行用户给的代码。
  · calc        —— AST 白名单求值，只放数字、四则、幂、开方、对数、三角、阶乘、gcd。

网页链接正文仍然走 services/web_page（web_fetch 工具），这里只在链接本身是
PDF/Word/纯文本文件时读文件本体。
"""
from __future__ import annotations

import ast
import html as _html
import io
import math
import operator
import re
import zlib
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

from nonebot import logger

from services import llm as llm_mod
from services import web_page

ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = (ROOT / "data").resolve()
SCOPE = ("private", "group")

_MAX_IN = 8 * 1024 * 1024       # 单个文件/链接读取上限
_MAX_CHARS = 6000               # 回给模型的正文上限
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
_TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".yaml",
             ".yml", ".ini", ".xml", ".py", ".js", ".ts", ".java", ".go",
             ".c", ".h", ".cpp", ".rs", ".sh", ".sql"}


# ============================================================
# 1) calc：安全数学计算（AST 白名单，不用 eval）
# ============================================================
_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_FUNCS = {
    "sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max,
    "log": math.log, "log2": math.log2, "log10": math.log10, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "floor": math.floor,
    "ceil": math.ceil, "factorial": math.factorial, "gcd": math.gcd, "pow": pow,
}


def _calc_node(node):
    if isinstance(node, ast.Expression):
        return _calc_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left, right = _calc_node(node.left), _calc_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 10000:
            raise ValueError("指数太大了（>10000）")
        return _BINOPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_calc_node(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in _FUNCS and not node.keywords:
        fn = _FUNCS[node.func.id]
        vals = [_calc_node(a) for a in node.args]
        if node.func.id == "factorial" and vals and vals[0] > 2000:
            raise ValueError("阶乘参数太大了（>2000）")
        return fn(*vals)
    raise ValueError(f"不支持的写法：{type(node).__name__}")


def _fmt_num(v) -> str:
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e16:
            return str(int(v))
        return f"{v:.12g}"
    return str(v)


async def _tool_calc(args: dict) -> str:
    expr = str(args.get("expression") or args.get("expr") or "").strip()
    if not expr:
        return "expression 不能为空，例如 123*456 或 sqrt(2)+pi。"
    if len(expr) > 300:
        return "表达式太长了（>300 字符）。"
    try:
        tree = ast.parse(expr, mode="eval")
        value = _calc_node(tree)
    except SyntaxError:
        return f"表达式语法不对：{expr[:120]}"
    except ZeroDivisionError:
        return "除以 0 了。"
    except OverflowError:
        return "结果溢出了（太大了）。"
    except ValueError as e:
        return f"算不了：{e}"
    except Exception as e:
        return f"算不了：{type(e).__name__}: {e}"
    return f"{expr} = {_fmt_num(value)}"


# ============================================================
# 2) doc_read：本地/链接文档阅读
# ============================================================
def _clean(text: str, limit: int) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t\u00a0]{2,}", " ", s)
    s = re.sub(r"\n[ \t]*\n+", "\n\n", s).strip()
    if len(s) > limit:
        s = s[:limit].rstrip() + f"\n……（截断，原文 {len(s)} 字，需要更多用 max_chars 调大）"
    return s


def _decode_text(blob: bytes) -> str:
    for enc in ("utf-8", "gb18030", "utf-16"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", "replace")


def _docx_text(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = set(z.namelist())
        parts = [z.read(n) for n in ("word/document.xml", "word/footnotes.xml",
                                     "word/endnotes.xml") if n in names]
        if not parts:
            raise ValueError("docx 里没有 word/document.xml（可能不是 Word 文档）")
        xml = "\n".join(p.decode("utf-8", "replace") for p in parts)
    xml = re.sub(r"(?is)<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"(?is)<w:br[^>]*/>", "\n", xml)
    xml = re.sub(r"(?is)</w:p>", "\n", xml)
    text = re.sub(r"(?s)<[^>]+>", "", xml)
    return _html.unescape(text)


def _pdf_unescape(raw: bytes) -> str:
    out = bytearray()
    i = 0
    esc = {0x6e: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12,
           0x28: 40, 0x29: 41, 0x5c: 92}
    while i < len(raw):
        c = raw[i]
        if c == 0x5c and i + 1 < len(raw):
            n = raw[i + 1]
            if n in esc:
                out.append(esc[n])
                i += 2
                continue
            if 0x30 <= n <= 0x37:
                j = i + 1
                oct_digits = bytearray()
                while j < len(raw) and len(oct_digits) < 3 and 0x30 <= raw[j] <= 0x37:
                    oct_digits.append(raw[j])
                    j += 1
                out.append(int(oct_digits, 8))
                i = j
                continue
            i += 2
            continue
        out.append(c)
        i += 1
    data = bytes(out)
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1", "replace")


def _pdf_text(blob: bytes) -> str:
    try:
        import pypdf  # type: ignore
    except Exception:
        pypdf = None
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(io.BytesIO(blob))
            text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
            if text.strip():
                return text
        except Exception as e:
            logger.debug(f"[TOOLKIT] pypdf 提取失败，走兜底: {type(e).__name__}: {e}")

    chunks = []
    for m in re.finditer(rb"(?s)stream\r?\n(.*?)\r?\nendstream", blob):
        data = m.group(1)
        if b"Tj" not in data and b"TJ" not in data:
            try:
                data = zlib.decompress(data)
            except Exception:
                continue
        if b"Tj" not in data and b"TJ" not in data:
            continue
        for seg in re.finditer(rb"(?s)BT(.*?)ET", data):
            parts = []
            for tok in re.finditer(
                    rb"(?s)\((?:\\\\.|[^\\\\()])*\)|T\*|\bTd\b|\bTD\b", seg.group(1)):
                t = tok.group(0)
                if t.startswith(b"("):
                    parts.append(_pdf_unescape(t[1:-1]))
                else:
                    parts.append("\n")
            chunks.append("".join(parts))
    text = _clean("\n".join(chunks), _MAX_CHARS)
    if len(re.sub(r"\s", "", text)) < 10:
        raise ValueError("PDF 里没提取到文本（可能是扫描件/图片 PDF，需要 OCR）")
    return text


def _local_path(raw: str):
    if raw.startswith("file://"):
        raw = raw[7:]
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / raw
    p = p.resolve()
    try:
        p.relative_to(DATA_ROOT)
    except ValueError:
        return None, f"只能读 data/ 里的文件（QQ 收到的文件在 data/uploads/），收到的是 {p}"
    if not p.is_file():
        return None, f"文件不存在：{p}"
    return p, ""


def _read_local(raw: str, max_chars: int) -> str:
    p, err = _local_path(raw)
    if err:
        return err
    size = p.stat().st_size
    if size > _MAX_IN:
        return f"文件 {size / 1048576:.1f}MB，超过读取上限 8MB。"
    ext = p.suffix.lower()
    try:
        if ext == ".docx":
            text, kind = _docx_text(p.read_bytes()), "docx"
        elif ext == ".pdf":
            text, kind = _pdf_text(p.read_bytes()), "pdf"
        elif ext == ".doc":
            return "老式 .doc 读不了（需要 libreoffice 转换）；请发 .docx / pdf / txt。"
        elif ext in _TEXT_EXT or ext == "":
            text, kind = _decode_text(p.read_bytes()), "文本"
        else:
            return f"不认识的文件类型 {ext or '无后缀'}（支持 txt/md/csv/json/log/html/docx/pdf）。"
    except ValueError as e:
        return f"读不了 {p.name}：{e}"
    except Exception as e:
        return f"读不了 {p.name}：{type(e).__name__}: {e}"
    text = _clean(text, max_chars)
    if not text:
        return f"{p.name} 里没有可读文本。"
    return f"【文档阅读】{p.name}（{kind}，{size / 1024:.0f} KB）\n{text}"


async def _read_url(url: str, max_chars: int) -> str:
    if web_page.should_skip(url):
        return "这类链接不抓（内网 / 图片 / 压缩包）。"
    suffix = Path(urlparse(url).path).suffix.lower()
    ctype = ""
    buf = bytearray()
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers={"User-Agent": _UA}) as c:
            async with c.stream("GET", url) as r:
                if r.status_code != 200:
                    return f"下载失败：HTTP {r.status_code}"
                ctype = str(r.headers.get("content-type") or "").lower()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > _MAX_IN:
                        return "文件超过 8MB，不读了。"
    except Exception as e:
        return f"下载失败：{type(e).__name__}: {e}"

    if "html" in ctype or suffix in (".htm", ".html"):
        page = await web_page.fetch_page(url)
        if page.get("error"):
            return f"网页读取失败：{page['error']}"
        text = _clean(page.get("text") or "", max_chars)
        return f"【网页阅读】{page.get('title') or url}\n{text}"

    try:
        if "pdf" in ctype or suffix == ".pdf":
            text, kind = _pdf_text(bytes(buf)), "pdf"
        elif suffix == ".docx" or "wordprocessingml" in ctype:
            text, kind = _docx_text(bytes(buf)), "docx"
        elif ctype.startswith("text/") or suffix in _TEXT_EXT:
            text, kind = _decode_text(bytes(buf)), "文本"
        else:
            return f"这个链接是 {ctype[:40] or '未知类型'}，不是文档/网页，读不了。"
    except ValueError as e:
        return f"读不了这个链接：{e}"
    except Exception as e:
        return f"读不了这个链接：{type(e).__name__}: {e}"
    text = _clean(text, max_chars)
    if not text:
        return "链接里的文件没有可读文本。"
    return f"【文档阅读】{url}（{kind}，{len(buf) / 1024:.0f} KB）\n{text}"


async def _tool_doc_read(args: dict) -> str:
    source = str(args.get("source") or args.get("url") or args.get("path") or "").strip()
    if not source:
        return "source 不能为空：给 data/ 里的路径或 http(s) 链接。"
    try:
        max_chars = int(args.get("max_chars") or 3000)
    except Exception:
        max_chars = 3000
    max_chars = max(200, min(max_chars, _MAX_CHARS))
    try:
        if re.match(r"(?i)^https?://", source):
            return await _read_url(source, max_chars)
        return _read_local(source, max_chars)
    except Exception as e:
        return f"读不了：{type(e).__name__}: {e}"


# ============================================================
# 3) code_analyze：静态分析（Python 用 ast，不执行）
# ============================================================
_RISKY_CALLS = {
    "eval", "exec", "compile", "os.system", "os.popen", "os.remove",
    "os.rmdir", "shutil.rmtree", "subprocess.run", "subprocess.Popen",
    "subprocess.call", "pickle.loads", "marshal.loads",
}
_FUNC_RE = re.compile(
    r"^[ \t]*(?:def|function|func|fn|sub|void|int|public|private)\s+"
    r"([A-Za-z_$][\w$]*)\s*[(<]", re.M)
_CLASS_RE = re.compile(r"^[ \t]*(?:class|struct|interface)\s+([A-Za-z_$][\w$]*)", re.M)


def _dotted(node) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _nest_depth(node, depth: int = 0) -> int:
    best = depth
    for ch in ast.iter_child_nodes(node):
        nd = depth + 1 if isinstance(ch, (
            ast.If, ast.For, ast.While, ast.With, ast.Try,
            ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else depth
        best = max(best, _nest_depth(ch, nd))
    return best


def _py_report(src: str) -> str:
    lines = src.splitlines()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        off = ""
        if e.lineno and e.lineno <= len(lines):
            off = f"\n  第 {e.lineno} 行：{lines[e.lineno - 1][:160]}"
        return (f"【代码分析 · Python】语法错误：第 {e.lineno} 行第 {e.offset} 列，"
                f"{e.msg}{off}")
    imports, classes, funcs, risky = [], [], [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or ".")
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ", ".join(a.arg for a in node.args.args)
            funcs.append(f"{node.name}({args})")
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in _RISKY_CALLS:
                risky.append(f"{name}@{node.lineno}")
    todo = [i + 1 for i, ln in enumerate(lines) if "TODO" in ln or "FIXME" in ln]
    long_lines = sum(1 for ln in lines if len(ln) > 120)
    out = [f"【代码分析 · Python】{len(lines)} 行 / {len(src)} 字符，语法通过"]
    out.append(f"结构：函数 {len(funcs)} 个" + (f"（{', '.join(funcs[:10])}）" if funcs else "")
               + f"；类 {len(classes)} 个" + (f"（{', '.join(classes[:10])}）" if classes else "")
               + f"；最大嵌套 {_nest_depth(tree)} 层")
    if imports:
        out.append("导入：" + ", ".join(sorted(set(imports))[:20]))
    if risky:
        out.append("风险调用（确认输入可信、路径可控）：" + ", ".join(risky[:10]))
    clues = []
    if todo:
        clues.append(f"TODO/FIXME {len(todo)} 处（第 {', '.join(map(str, todo[:8]))} 行）")
    if long_lines:
        clues.append(f"超过 120 字符的行 {long_lines} 行")
    if clues:
        out.append("可读性线索：" + "；".join(clues))
    return "\n".join(out)


def _generic_report(src: str, lang: str) -> str:
    lines = src.splitlines()
    funcs = _FUNC_RE.findall(src)
    classes = _CLASS_RE.findall(src)
    risky = re.findall(r"\b(?:eval|exec|system|popen)\s*\(", src)
    todo = [i + 1 for i, ln in enumerate(lines) if "TODO" in ln or "FIXME" in ln]
    out = [f"【代码分析 · {lang or '通用'}】{len(lines)} 行 / {len(src)} 字符（非 Python，只做文本级检查）"]
    if funcs or classes:
        out.append(f"函数 {len(funcs)} 个；类 {len(classes)} 个")
    if risky:
        out.append(f"风险调用 {len(risky)} 处（eval/exec/system 这类能执行任意代码）")
    if todo:
        out.append(f"TODO/FIXME {len(todo)} 处（第 {', '.join(map(str, todo[:8]))} 行）")
    bal = {o: src.count(o) - src.count(c) for o, c in (("(", ")"), ("[", "]"), ("{", "}"))}
    bad = [f"{o} = {n:+d}" for o, n in bal.items() if n]
    if bad:
        out.append("括号不平衡：" + "，".join(bad))
    return "\n".join(out)


async def _tool_code_analyze(args: dict) -> str:
    source = str(args.get("source") or args.get("code") or "").strip()
    if not source:
        return "source 不能为空：贴代码，或给 data/ 下的代码文件路径。"
    lang = str(args.get("language") or "").strip().lower()
    if "\n" not in source and len(source) < 300:
        p, err = _local_path(source)
        if p is not None:
            if p.stat().st_size > 512 * 1024:
                return "代码文件超过 512KB，不分析了。"
            source = _decode_text(p.read_bytes())
            lang = lang or p.suffix.lstrip(".").lower()
    if len(source) > 200_000:
        return "代码超过 20 万字符，不分析了。"
    try:
        if lang in ("", "py", "python") and (
                lang or re.search(r"^\s*(?:def |class |import |from \w+ import )", source, re.M)):
            return _py_report(source)
        return _generic_report(source, lang or "通用")
    except RecursionError:
        return "代码嵌套太深，分析不了。"
    except Exception as e:
        return f"分析失败：{type(e).__name__}: {e}"


# ============================================================
# 注册（描述写足触发词，工具 RAG 才能按语义挂上）
# ============================================================
llm_mod.register_tool(
    {
        "type": "function",
        "function": {
            "name": "calc",
            "description": (
                "数学计算器：四则运算、括号、幂（**）、开方 sqrt、对数 log/log2/log10、"
                "三角函数、阶乘 factorial、gcd，支持 pi/e/tau 常量。"
                "聊天里出现「算一下 / 帮我算 / 等于多少 / 多少乘多少 / 百分之几 / 平均值」"
                "这类需要精确结果的算术请求时调用，别口算。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "数学表达式，如 123*456、sqrt(2)+pi、(1+0.05)**12",
                    },
                },
                "required": ["expression"],
            },
        },
        "_keywords": "算 计算 算术 数学 等于 多少 平方 开方 百分比 平均",
    },
    _tool_calc,
    scope=SCOPE,
)

llm_mod.register_tool(
    {
        "type": "function",
        "function": {
            "name": "doc_read",
            "description": (
                "文档阅读：读 data/ 下的本地文件（QQ 收到的文件在 data/uploads/）"
                "或 http(s) 链接，支持 txt/md/csv/json/log/html/docx/pdf。"
                "用户发文件或链接让你「看看写了什么 / 总结这份文档 / 读一下这个 PDF / "
                "这份 Word 讲了啥 / 这页内容是什么」时调用；"
                "普通网页正文也可以用（和 web_fetch 等价）。图片/视频理解另有工具。"
                "扫描件 PDF 抽不出字会直说需要 OCR。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "data/ 下的文件路径（可写 data/uploads/20261130/x.pdf）或 http(s) 链接",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "最多返回多少字，默认 3000，上限 6000",
                    },
                },
                "required": ["source"],
            },
        },
        "_keywords": "pdf docx word 文档 文件 读取 阅读 总结 看了什么 讲了什么 内容",
    },
    _tool_doc_read,
    scope=SCOPE,
)

llm_mod.register_tool(
    {
        "type": "function",
        "function": {
            "name": "code_analyze",
            "description": (
                "代码分析：贴一段代码或给 data/ 下的代码文件，做静态检查 —— "
                "Python 走 AST（语法错误定位、函数/类结构、最大嵌套、导入、"
                "eval/exec/os.system 等危险调用、超长行/TODO），其他语言做文本级检查。"
                "用户说「帮我看看这段代码 / 有没有 bug 或语法问题 / 分析一下这个脚本 / "
                "这段代码写得怎么样」时调用。只分析不执行代码。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "代码原文，或 data/ 下的代码文件路径",
                    },
                    "language": {
                        "type": "string",
                        "description": "可选：python / js / go / java 等；不填自动判断",
                    },
                },
                "required": ["source"],
            },
        },
        "_keywords": "代码 脚本 语法 错误 bug 分析 检查 报错 这段",
    },
    _tool_code_analyze,
    scope=SCOPE,
)

logger.info("[TOOLKIT] 文档/代码/数学工具已挂上：doc_read, code_analyze, calc")
