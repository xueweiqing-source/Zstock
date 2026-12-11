"""数据源统一出口

**对外只从这里 import**。函数名与签名尽量保持与 1.x `scrapers.py` 一致，
使 `run_pipeline.py` / blueprint 只需改 import 路径，无需改调用逻辑。

命名映射（1.x → 2.0）：
    fetch_em_popularity   → eastmoney.fetch_popularity
    fetch_ths_hot         → ths.fetch_hot
    fetch_em_hk_by_amount → eastmoney.fetch_hk_by_amount
    fetch_em_hk_by_change → eastmoney.fetch_hk_by_change
    fetch_quotes_batch    → tencent.fetch_quotes_batch
    parse_tencent_quote   → tencent.parse_quote
    fetch_kline           → tencent.fetch_kline
    fetch_fundamentals    → eastmoney.fetch_fundamentals
    fetch_news            → eastmoney.fetch_news
    fetch_indices         → pool.fetch_indices
    fetch_market_overview → pool.fetch_market_overview
    build_stock_pool      → pool.build_stock_pool
    INDEX_SECMAP          → pool.INDEX_SECMAP（大盘预测取 K 线的指数表）

2.0 新增：
    fetch_foreign_news    国外新闻 RSS（消息栏国外栏）
    fetch_stock_detail    东财个股详情（港股 PB 补齐）
    fetch_week52          52 周高低（前复权口径，自选池「位置」列用）
"""
from __future__ import annotations

import config as C
from services.providers import eastmoney, pool, rss, tencent, ths
from services.providers.base import breaker, cache, first_ok, http, now_iso

# ---------- 基础设施（供上层做降级/观测）----------
base = __import__("services.providers.base", fromlist=["base"])

# ---------- 热股池 ----------
fetch_em_popularity = eastmoney.fetch_popularity
fetch_ths_hot = ths.fetch_hot
fetch_em_hk_by_amount = eastmoney.fetch_hk_by_amount
fetch_em_hk_by_change = eastmoney.fetch_hk_by_change
build_stock_pool = pool.build_stock_pool

# ---------- 行情 / K 线 ----------
fetch_quotes_batch = tencent.fetch_quotes_batch
parse_tencent_quote = tencent.parse_quote
fetch_em_us_by_amount = eastmoney.fetch_us_by_amount   # 美股热度代理（成交额榜）
fetch_us_kline_ex = eastmoney.fetch_us_kline_ex        # 美股 K 线（东财，唯一可用源）
us_strip_exchange = tencent.us_strip_exchange


def fetch_kline_ex(market: str, code: str, days: int = None,
                   fq: str = "qfq", start: str = "", end: str = "",
                   period: str = "day"):
    """个股日线 + **实际生效的复权口径**（按市场路由）。

    **美股必须走东财**（2026-12-10 实测，PRD §6.3.3 / Q10）：
    腾讯 us 的 fqkline / usfqkline / newfqkline / kline 四个通道都只回 2 根
    （2011-06-02 + 当日），同参数下港股回 300 根、A 股回 301 根，
    证明是腾讯美股历史通道退化而非参数问题。拿 2 根算 MACD/KDJ/RSI 全是废数，
    所以美股直接路由到东财（AAPL 实测 10648 根全历史）。

    东财不支持 start/end 区间（beg/end 传具体日期会被断连），
    美股按 `days` 取最近 N 根后在本地按区间裁剪，语义与其它市场保持一致。
    """
    d = C.KLINE_DAYS if days is None else days
    if (market or "").upper() == "US":
        # 东财 lmt 是"最近 N 根"，要区间就得多取再裁；给足余量避免裁完不够
        want = max(d, 1)
        if start or end:
            want = max(want, C.KLINE_DAYS * 4)
        r = eastmoney.fetch_us_kline_ex(code, days=want, fq=fq, period=period)
        rows = r.get("rows") or []
        if start:
            rows = [x for x in rows if x["date"] >= start]
        if end:
            rows = [x for x in rows if x["date"] <= end]
        if d and len(rows) > d:
            rows = rows[-d:]
        return {"rows": rows, "fq": r.get("fq", ""),
                "source": r.get("source"), "secid": r.get("secid")}
    return tencent.fetch_kline_ex(market, code, d, fq, start, end)


def fetch_kline(market: str, code: str, days: int = None,
                fq: str = "qfq", start: str = "", end: str = "",
                period: str = "day"):
    """个股日线（只要 rows 的调用方用这个；落库必须用 fetch_kline_ex 拿实际口径）。"""
    d = C.KLINE_DAYS if days is None else days
    return fetch_kline_ex(market, code, d, fq, start, end, period)["rows"]


fetch_index_kline_raw = tencent.fetch_index_kline  # 指数专用（fqkline 不支持指数）
infer_a_market = tencent.infer_a_market
to_tencent_symbol = tencent.to_tencent_symbol
market_from_symbol = tencent.market_from_symbol
kline_fq_supported = tencent.kline_fq_supported
ths_map_market = ths.map_market

# ---------- 财务 / 详情 ----------
fetch_fundamentals = eastmoney.fetch_fundamentals
fetch_stock_detail = eastmoney.fetch_stock_detail
fetch_week52 = eastmoney.fetch_week52   # 52 周高低（前复权口径，与现价可比）
em_secucode = eastmoney.em_secucode
em_secid = eastmoney.em_secid

# ---------- 新闻 ----------
fetch_news = eastmoney.fetch_news
fetch_foreign_news = rss.fetch_foreign_news
fetch_rss_feed = rss.fetch_feed

# ---------- 指数 / 市场概览 ----------
INDEX_SECMAP = pool.INDEX_SECMAP
fetch_indices = pool.fetch_indices
fetch_index_kline = pool.fetch_index_kline
fetch_market_overview = pool.fetch_market_overview
# 指数日线（东财 push2his，全市场通用；供 index_daily 回补）
fetch_index_daily_klines = eastmoney.fetch_index_daily_klines
# 全部指数映射（key 是东财 secid，value 是中文名），回补脚本按它遍历
MARKET_SECS = pool.MARKET_SECS
# 日线口径的 secid 改写表（港股指数实时/日线前缀不一致，见 pool.KLINE_SECID 注释）
KLINE_SECID = pool.KLINE_SECID

__all__ = [
    # 基础设施
    "http", "cache", "breaker", "first_ok", "now_iso", "base",
    # 热股池
    "fetch_em_popularity", "fetch_ths_hot", "fetch_em_hk_by_amount",
    "fetch_em_hk_by_change", "fetch_em_us_by_amount", "build_stock_pool",
    # 行情
    "fetch_quotes_batch", "parse_tencent_quote", "fetch_kline", "fetch_kline_ex",
    "fetch_index_kline_raw", "fetch_us_kline_ex", "us_strip_exchange",
    "infer_a_market", "to_tencent_symbol", "market_from_symbol",
    "kline_fq_supported", "ths_map_market",
    # 财务
    "fetch_fundamentals", "fetch_stock_detail", "fetch_week52",
    "em_secucode", "em_secid",
    # 新闻
    "fetch_news", "fetch_foreign_news", "fetch_rss_feed",
    # 指数
    "INDEX_SECMAP", "fetch_indices", "fetch_index_kline", "fetch_market_overview",
    "fetch_index_daily_klines", "MARKET_SECS", "KLINE_SECID",
]
