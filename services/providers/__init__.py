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
fetch_kline = tencent.fetch_kline
fetch_kline_ex = tencent.fetch_kline_ex  # 带实际复权口径，落库必须用这个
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

__all__ = [
    # 基础设施
    "http", "cache", "breaker", "first_ok", "now_iso", "base",
    # 热股池
    "fetch_em_popularity", "fetch_ths_hot", "fetch_em_hk_by_amount",
    "fetch_em_hk_by_change", "build_stock_pool",
    # 行情
    "fetch_quotes_batch", "parse_tencent_quote", "fetch_kline", "fetch_kline_ex",
    "fetch_index_kline_raw",
    "infer_a_market", "to_tencent_symbol", "market_from_symbol",
    "kline_fq_supported", "ths_map_market",
    # 财务
    "fetch_fundamentals", "fetch_stock_detail", "fetch_week52",
    "em_secucode", "em_secid",
    # 新闻
    "fetch_news", "fetch_foreign_news", "fetch_rss_feed",
    # 指数
    "INDEX_SECMAP", "fetch_indices", "fetch_index_kline", "fetch_market_overview",
]
