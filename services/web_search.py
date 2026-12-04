# services/web_search.py
import os
import asyncio
import time
from nonebot import get_driver, logger, require

from .text import strip_html


def _published_map(response) -> dict:
    """从原始响应里取「URL → 来源给的发布时间」。

    Tavily 字段：published_date（部分结果有）；Serper：date。
    取不到就空，绝不拿抓取时间冒充事件时间。
    """
    out = {}
    try:
        raw = getattr(response, "raw", None) or {}
        if getattr(response, "source", "") == "tavily":
            for r in raw.get("results", []) or []:
                u = str(r.get("url") or "")
                d = (r.get("published_date") or r.get("publishedDate")
                     or r.get("date") or "")
                if u:
                    out[u] = str(d)[:40]
        elif getattr(response, "source", "") == "serper":
            for r in raw.get("organic", []) or []:
                u = str(r.get("link") or "")
                d = r.get("date") or ""
                if u:
                    out[u] = str(d)[:40]
    except Exception:
        pass
    return out


def render_response(response) -> str:
    """把搜索结果渲染成带时间的文本（事件时间 / 抓取时间分开）。"""
    fetched = time.strftime("%Y-%m-%d %H:%M")
    dates = _published_map(response)
    snippets = [
        f"【搜索时间】抓取：{fetched}；事件时间以每条来源为准；"
        "来源没写事件时间的，不要当成「今天/最近发生」。"
    ]

    # ⚠️ 所有字段都要过 strip_html：
    #    Tavily 的 answer / content 常带 <br>、<b>，直接进 prompt 会被模型抄进回复
    answer = strip_html(response.answer or "")
    if answer:
        snippets.append(f"综合摘要（时间以来源为准）：{answer}")

    for i, r in enumerate(response.results, 1):
        title = strip_html(r.title or "")
        body = strip_html(r.content or "")
        content = body if len(body) <= 200 else body[:200] + "..."
        _d = str(dates.get(str(r.url or ""), "") or "").strip()
        _when = (f"事件时间：{_d}" if _d else
                 "事件时间：来源未给（只知道抓取时间，别当成现在发生）")
        snippets.append(
            f"{i}. {title}\n   {_when}｜抓取：{fetched}\n   摘要：{content}")

    result_text = "\n".join(snippets)

    image_urls = []
    if hasattr(response, "raw") and response.raw:
        for img_url in response.raw.get("images", []):
            if isinstance(img_url, str):
                image_urls.append(img_url)
            elif isinstance(img_url, dict) and "url" in img_url:
                image_urls.append(img_url["url"])

    if image_urls:
        result_text += "\n\n【相关图片链接】\n" + "\n".join(image_urls[:2])

    return result_text


async def fetch_web_search(query: str) -> str:
    """借用 tavily_search 插件的智能搜索功能，带 10 秒强制熔断"""
    logger.info(f"[WebSearch] 开始处理搜索请求: {query}")

    try:
        tavily_plugin = require("nonebot_plugin_tavily_search")
        smart_web_search = tavily_plugin.smart_web_search
    except Exception as e:
        logger.error(f"[WebSearch] ❌ 无法加载 tavily 插件: {e}")
        return ""

    driver_config = get_driver().config
    tavily_key = getattr(driver_config, "tavily_api_key", os.getenv("TAVILY_API_KEY", ""))
    serper_key = getattr(driver_config, "serper_api_key", os.getenv("SERPER_API_KEY", ""))

    if not tavily_key and not serper_key:
        logger.warning("[WebSearch] ⚠️ 未配置 TAVILY_API_KEY，无法搜索！")
        return ""

    try:
        async def _do_search():
            return await smart_web_search(
                query=query,
                tavily_key=tavily_key,
                serper_key=serper_key,
                max_results=3,
                search_depth="basic"
            )

        response = await asyncio.wait_for(_do_search(), timeout=10.0)
        logger.info(f"[WebSearch] ✅ Tavily 返回成功，数据来源: {response.source}")

        return render_response(response)

    except asyncio.TimeoutError:
        logger.error("[WebSearch] ❌ Tavily 搜索超时（超过10秒），放弃本次搜索。")
        return ""
    except Exception as e:
        logger.error(f"[WebSearch] ❌ 搜索过程中发生异常: {type(e).__name__} - {e}")
        return ""

