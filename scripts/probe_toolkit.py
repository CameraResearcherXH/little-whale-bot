#!/usr/bin/env python3
"""文档/代码/数学工具 + 自造工具协议 离线探针（2026-11-30）。

不连 NapCat、不调模型、不发消息：
  1. 直接跑 doc_read / code_analyze / calc 三个 handler（含手搓 docx/pdf）；
  2. 抽样断言 tools_for 的动态检索（算数→calc、读 PDF→doc_read、看代码→code_analyze）；
  3. 断言自造工具写前查重：已有能力（读 PDF）拒写、没有的能力放行。

用法（服务器 one-off 容器，网络断掉）：
    docker run --rm --network none -v /tmp/simroot:/app -w /app <image> \
        python scripts/probe_toolkit.py
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import zipfile
from pathlib import Path

import nonebot

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

nonebot.init()

from plugins import chat  # noqa: F401  注册内置工具，接近真实注册表
from plugins import self_tools as ST
from plugins import toolkit as TK
from services import llm

llm.set_availability(lambda name: (True, ""))

WORK = ROOT / "data" / "_probe_toolkit"
FAILS: list = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" → {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def make_docx(path: Path) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>探针 docx 第一段</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>第二段 abc 123</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"/>',
        )
        z.writestr("word/document.xml", xml)


def make_pdf(path: Path) -> None:
    body = (
        b"%PDF-1.4\n"
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>endobj\n"
        b"4 0 obj<< /Length 60 >>\nstream\n"
        b"BT /F1 12 Tf 20 100 Td (Hello PDF probe 2026) Tj ET\n"
        b"endstream\nendobj\n"
        b"trailer<< /Root 1 0 R /Size 5 >>\n%%EOF\n"
    )
    path.write_bytes(body)


async def main() -> int:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    try:
        txt = WORK / "sample.txt"
        txt.write_text("你好，这是探针文本。\n第二行内容。", encoding="utf-8")
        docx = WORK / "sample.docx"
        make_docx(docx)
        pdf = WORK / "sample.pdf"
        make_pdf(pdf)

        call = lambda name, args: llm.TOOL_HANDLERS[name](args)  # noqa: E731

        r = await call("calc", {"expression": "123*456"})
        check("calc 四则", r.endswith("= 56088"), r)
        r = await call("calc", {"expression": "sqrt(2)**2"})
        check("calc 开方幂", "= 2" in r, r)
        r = await call("calc", {"expression": "__import__('os').system('dir')"})
        check("calc 拒绝任意代码", "不支持" in r or "算不了" in r, r)
        r = await call("calc", {"expression": "1/0"})
        check("calc 除零", "除以 0" in r, r)

        r = await call("doc_read", {"source": "data/_probe_toolkit/sample.txt"})
        check("doc_read txt", "探针文本" in r, r[:80])
        r = await call("doc_read", {"source": "data/_probe_toolkit/sample.docx"})
        check("doc_read docx", "探针 docx 第一段" in r and "第二段" in r, r[:80])
        r = await call("doc_read", {"source": "data/_probe_toolkit/sample.pdf"})
        check("doc_read pdf", "Hello PDF probe 2026" in r, r[:80])
        r = await call("doc_read", {"source": "bot.py"})
        check("doc_read 拒绝 data 外路径", "只能读 data/" in r, r[:80])
        r = await call("doc_read", {"source": "data/_probe_toolkit/none.pdf"})
        check("doc_read 缺文件诚实报错", "文件不存在" in r, r[:80])

        bad = "def f(:\n    pass\n"
        r = await call("code_analyze", {"source": bad})
        check("code_analyze 语法错误定位", "语法错误" in r and "行" in r, r[:80])
        good = "import os\n\nclass A:\n    pass\n\ndef f(x):\n    if x:\n        return eval(x)\n    return 0\n"
        r = await call("code_analyze", {"source": good})
        check("code_analyze 结构与风险调用",
              "函数 1 个" in r and "eval@" in r and "os" in r, r.replace("\n", " | ")[:120])
        r = await call("code_analyze", {"source": "function hi(){\n  return 1;\n}\n", "language": "js"})
        check("code_analyze 非 Python 兜底", "通用" in r or "js" in r, r[:80])

        # 动态检索：工具 RAG 能按语义把新工具挂上来
        for key, q, want in (
                ("private_1", "帮我算一下 123 乘 456 等于多少", "calc"),
                ("private_1", "帮我读一下这个 PDF 文件讲了什么", "doc_read"),
                ("private_1", "帮我看看这段代码有没有 bug", "code_analyze"),
                ("group_1", "这份 Word 文档你读一下总结", "doc_read"),
                ("private_1", "来一首周杰伦的歌", "sing"),
        ):
            names = [s["function"]["name"] for s in llm.tools_for(key, q, "command")]
            check(f"tools_for 命中 {want}", want in names, f"挂上 {names}")

        # 自造工具协议：写前查重（已有能力拒写 / 没有的能力放行）
        hit, _desc, sc = ST._existing_match("read_pdf", "读取 PDF 文件的文字内容并总结")
        check("查重命中 doc_read", hit == "doc_read" and sc >= ST.SELF_TOOL_DUP_SCORE,
              f"{hit} {sc:.1f}")
        hit2, _d2, sc2 = ST._existing_match("weather_forecast", "查询明天天气预报气温降雨")
        check("查重命中自造工具 mytool_weather", hit2 == "mytool_weather"
              and sc2 >= ST.SELF_TOOL_DUP_SCORE, f"{hit2} {sc2:.1f}")
        hit3, _d3, sc3 = ST._existing_match("qr_code", "把文本生成二维码图片")
        check("查重放行新能力", sc3 < ST.SELF_TOOL_DUP_SCORE, f"{hit3} {sc3:.1f}")
        _old = ST.SELF_TOOL_OWNER_ONLY
        ST.SELF_TOOL_OWNER_ONLY = False
        try:
            r = await ST._tool_write({
                "name": "read_pdf", "code": "print('hi')",
                "description": "读取 PDF 文件的文字内容并总结", "keywords": "pdf 文档 读取",
            })
        finally:
            ST.SELF_TOOL_OWNER_ONLY = _old
        check("自造工具拒写已有能力", r.startswith("没写") and "doc_read" in r, r[:100])

        # 自造工具协议闭环：带 keywords 注册后，工具 RAG 能把它检索出来
        ST._register_dynamic("exchange_rate", "美元人民币汇率换算", {},
                             "汇率 换算 美元 人民币")
        names = [s["function"]["name"] for s in
                 llm.tools_for("private_1", "今天美元汇率多少 帮我换算一下", "ask")]
        check("自造工具进 RAG 可动态检索", "mytool_exchange_rate" in names, str(names))

        names = [s["function"]["name"] for s in llm.TOOLS_SPEC]
        check("注册表含三个新工具",
              all(n in names for n in ("calc", "doc_read", "code_analyze")), str(len(names)))
    finally:
        shutil.rmtree(WORK, ignore_errors=True)

    print("\nPROBE_FAILS", len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
