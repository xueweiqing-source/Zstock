"""国外财经新闻 RSS（消息栏国外栏）

2026-12-07 经容器代理实测可达性（PRD §11.2.8.6）：
    Google News RSS  200 / 133KB / 0.49s   ✅
    CNBC RSS         200 / 19KB  / 0.80s   ✅
    Investing.com    200 / 4KB   / 0.47s   ✅
    BBC Business     200 / 34KB  / 1.01s   ✅
    FT RSS           200 / 7KB   / 1.25s   ✅
    Reuters RSS      404（**已失效，从源列表移除**）

⚠️ 单源链路抖动（坑 11）：曾出现 Google News 连续 15/15 `SSLError`（0.08s 极快失败），
   约 3 分钟后自行恢复，期间 BBC/CNBC 仍 100% 正常。
   因此 `fetch_foreign_news()` 做**源级隔离**：单源失败只降级该源，不清空整栏。

RSS 解析用标准库 `xml.etree.ElementTree`，不引入新依赖。
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, List
from xml.etree import ElementTree

import config as C
from services.providers.base import http, now_iso, source_gate

log = logging.getLogger("providers.rss")

# (源标识, URL, 名称)。Reuters 已失效，不在列表内。
FEEDS: List[tuple] = [
    (C.SRC_GOOGLE_NEWS,
     "https://news.google.com/rss/search?q=stock+market&hl=en-US&gl=US&ceid=US:en",
     "Google News"),
    (C.SRC_CNBC,
     "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
     "CNBC"),
    (C.SRC_INVESTING, "https://www.investing.com/rss/news.rss", "Investing.com"),
    (C.SRC_BBC, "https://feeds.bbci.co.uk/news/business/rss.xml", "BBC Business"),
    (C.SRC_FT, "https://www.ft.com/rss/home", "Financial Times"),
]

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean(text: str, limit: int) -> str:
    """去 HTML 标签 + 压缩空白"""
    if not text:
        return ""
    t = _WS_RE.sub(" ", _TAG_RE.sub("", text)).strip()
    return t[:limit]


def _parse_rss(xml_text: str, source: str, limit: int) -> List[dict]:
    """解析 RSS 2.0，返回 [{time, title, summary, url, source, region}]"""
    out: List[dict] = []
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as e:
        log.warning("RSS 解析失败 %s: %s", source, e)
        return out

    # 兼容 RSS 2.0 (<channel><item>) 与 Atom (<entry>)
    items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    for it in items[:limit]:
        title = _clean(_text(it, "title"), 200)
        if not title:
            continue
        link = _text(it, "link")
        if not link:
            # Atom 的 link 是属性
            el = it.find("{http://www.w3.org/2005/Atom}link")
            link = el.get("href") if el is not None else ""
        out.append({
            "time": _clean(_text(it, "pubDate") or _text(it, "published")
                           or _text(it, "{http://purl.org/dc/elements/1.1/}date"), 32),
            "title": title,
            "summary": _clean(_text(it, "description") or _text(it, "summary"), 400),
            "url": link or "",
            "source": source,
            "region": "foreign",
            "fetched_at": now_iso(),
        })
    return out


def _text(item, tag: str) -> str:
    el = item.find(tag)
    if el is None:
        return ""
    return (el.text or "").strip()


@source_gate("rss", [])
def fetch_feed(source: str, url: str, limit: int = 20) -> List[dict]:
    """抓单个 RSS 源。失败返回 []（不抛异常，由调用方做源级隔离）"""
    text = http.get(url)
    if not isinstance(text, str) or "<" not in text[:200]:
        return []
    return _parse_rss(text, source, limit)


def _ts_key(item: dict) -> float:
    """按发布时间排序用的时间戳（解析失败排最后，绝不臆测）"""
    raw = (item.get("time") or "").strip()
    if not raw:
        return 0.0
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(raw).timestamp()
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(raw, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


@source_gate("rss", lambda: {"items": [], "failed_sources": ["国外 RSS（已手动摘除）"],
                             "total_fetched": 0, "fetched_at": now_iso()})
def fetch_foreign_news(per_source: int = 10, total: int = 10) -> Dict[str, object]:
    """国外 TOP N 新闻，源级隔离 + 多源互备。

    返回 {"items": [...], "failed_sources": [...], "fetched_at": ...}
    - 单源失败只记入 failed_sources，不影响其他源
    - 全部失败时 items 为空数组，前端展示"国外源暂不可用"而非空白
    - 5 个源**并发**抓取：串行时单源超时 15s×3 重试会把整栏拖到分钟级
      （首页要求三区块互不阻塞，PRD §1.4）
    """
    items: List[dict] = []
    failed: List[str] = []

    def _one(entry: tuple) -> tuple:
        source, url, name = entry
        try:
            return name, fetch_feed(source, url, per_source)
        except Exception as e:  # noqa: BLE001
            log.warning("RSS 源异常 %s: %s", name, e)
            return name, []

    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        for name, got in pool.map(_one, FEEDS):
            if not got:
                failed.append(name)
                continue
            items.extend(got)

    # 按真实发布时间倒序（原先用原始字符串排序，跨格式会错序）
    items.sort(key=_ts_key, reverse=True)
    return {
        "items": items[:total],
        "failed_sources": failed,
        "total_fetched": len(items),
        "fetched_at": now_iso(),
    }
