"""跨源合并：热股池构建 + 市场概览（缓存 / singleflight / 降级）

这两块不属于任何单一数据源，所以独立于 providers。

关键设计（PRD §5.1 / §6.1.3 / §11.2.3 坑 10）：
- 市场概览走 **TTL 缓存 + singleflight**：前端 5s 轮询不叠加外网调用
- 东财失败时**降级腾讯**（腾讯限流宽松，实测 0.2s 返回）
- 只缓存有效结果，失败结果不写缓存（下次重试）
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import config as C
from services.providers import eastmoney as EM
from services.providers import tencent as TC
from services.providers import ths as THS
from services.providers.base import cache, now_iso

log = logging.getLogger("providers.pool")


# ============================================================
# 热股池
# ============================================================

def build_stock_pool() -> Dict[str, Any]:
    """合并 A 股 + 港股热股，去重，标注来源与抓取时间。

    规则：
    - A 股：东财人气榜 TOP100 ∪ 同花顺热股 TOP100
    - 港股：东财成交额榜 TOP100 ∪ 涨幅榜 TOP50（人气榜不覆盖港股，如实标注为热度代理）
    - 去重：同一市场内按代码去重，保留排名靠前/来源更多的记录，合并来源
    """
    fetched_at = now_iso()
    a_em = EM.fetch_popularity("", C.TOP_N_A)
    a_ths = THS.fetch_hot("a", C.TOP_N_A)
    hk_amt = EM.fetch_hk_by_amount(C.TOP_N_HK)
    hk_chg = EM.fetch_hk_by_change(50)

    def _merge(lists: List[List[dict]], market: str) -> List[dict]:
        merged: Dict[str, dict] = {}
        for lst in lists:
            for item in lst:
                key = item["code"]
                # 保留标的自身的精确市场（SH/SZ/HK），分组标签只作兜底
                item_mkt = item.get("market") or market
                if key in merged:
                    base = merged[key]
                    srcs = base.setdefault("sources", [])
                    sd = base.setdefault("sources_detail", [])
                    if item.get("source") and item["source"] not in srcs:
                        srcs.append(item["source"])
                    if item.get("source_detail") and item["source_detail"] not in sd:
                        sd.append(item["source_detail"])
                    # 保留更靠前的排名
                    if item.get("rank") is not None:
                        if base.get("rank") is None or item["rank"] < base["rank"]:
                            base["rank"] = item["rank"]
                    for k in ("name", "tags", "popularity", "heat", "amount"):
                        if base.get(k) in (None, "", []) and item.get(k) not in (None, "", []):
                            base[k] = item[k]
                else:
                    item = dict(item)
                    item["market"] = item_mkt
                    item.setdefault("sources", [item["source"]] if item.get("source") else [])
                    item.setdefault("sources_detail",
                                    [item["source_detail"]] if item.get("source_detail") else [])
                    merged[key] = item
        return sorted(merged.values(), key=lambda x: (x.get("rank") is None, x.get("rank") or 9999))

    pool_a = _merge([a_em, a_ths], "SH")
    pool_hk = _merge([hk_amt, hk_chg], "HK")

    notes: List[str] = []
    if not a_em:
        notes.append("东财人气榜不可用（可能触发限流），A股池仅来自同花顺")
    if not a_ths:
        notes.append("同花顺热股榜不可用，A股池仅来自东财")
    if not hk_amt and not hk_chg:
        notes.append("港股榜不可用，港股池为空")
    notes.append("港股为成交额/涨幅榜代理口径（人气榜不覆盖港股）")

    return {
        "fetched_at": fetched_at,
        "pool_a": pool_a,
        "pool_hk": pool_hk,
        "counts": {"a": len(pool_a), "hk": len(pool_hk)},
        "notes": notes,
    }


# ============================================================
# 市场概览
# ============================================================

MARKET_SECS = {
    "a_shares": {
        "1.000001": "上证指数", "0.399001": "深证成指", "0.399006": "创业板指",
        "1.000688": "科创50", "1.000300": "沪深300",
    },
    "a_turnover": {
        "1.000001": "沪市",
        "0.399106": "深市",   # 深证综指：覆盖全部深市个股，用于成交额合计
    },
    "hk": {
        "100.HSI": "恒生指数", "100.HSTECH": "恒生科技", "100.HSCEI": "国企指数",
    },
    "us": {
        "100.DJIA": "道琼斯", "100.SPX": "标普500",
        "100.NDX": "纳斯达克", "100.NDX100": "纳斯达克100",
    },
    "asia": {
        "100.N225": "日经225", "100.KS11": "韩国KOSPI",
        "100.STI": "新加坡海峡", "100.SENSEX": "印度SENSEX",
    },
    "europe": {
        "100.FTSE": "英国富时100", "100.GDAXI": "德国DAX", "100.FCHI": "法国CAC40",
    },
}

# 腾讯兜底代码（东财被限流时用）
TENCENT_FALLBACK = {
    "us": {"usDJI": "道琼斯", "usIXIC": "纳斯达克", "usINX": "标普500"},
    "hk": {"hkHSI": "恒生指数", "hkHSTECH": "恒生科技"},
    "a_shares": {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指"},
}


def _indices_with_fallback(group: str) -> List[Dict]:
    """先东财，失败/漏返回再腾讯补缺（坑 10 对策）"""
    rows = EM.fetch_index_batch(MARKET_SECS[group])
    trows = TC.fetch_index_batch(TENCENT_FALLBACK.get(group, {}))
    for t in trows:
        if not any(r["name"] == t["name"] for r in rows):
            rows.append(t)
    return rows


def _do_a() -> Dict[str, Any]:
    rows = _indices_with_fallback("a_shares")
    # 两市成交额（沪市 + 深证综指），东财 f6 单位为元
    turnover_rows = EM.fetch_index_batch(MARKET_SECS["a_turnover"])
    sh_amt = next((r["amount_yi"] for r in turnover_rows if r.get("code") == "000001"), None)
    sz_amt = next((r["amount_yi"] for r in turnover_rows if r.get("code") == "399106"), None)
    turnover = {}
    if sh_amt is not None and sz_amt is not None:
        turnover = {
            "total_yi": round((sh_amt + sz_amt) / 1e8, 1),
            "sh_yi": round(sh_amt / 1e8, 1),
            "sz_yi": round(sz_amt / 1e8, 1),
        }
    return {"indices": rows, "breadth": EM.fetch_breadth(MARKET_SECS["a_shares"]),
            "turnover": turnover}


def _fetch_market_overview_raw() -> Dict[str, Any]:
    """并行拉取各分区（无缓存）"""
    out: Dict[str, Any] = {"fetched_at": now_iso()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        fa = pool.submit(_do_a)
        fh = pool.submit(lambda: {"indices": _indices_with_fallback("hk")})
        fu = pool.submit(lambda: _indices_with_fallback("us"))
        fs = pool.submit(lambda: _indices_with_fallback("asia"))
        fe = pool.submit(lambda: _indices_with_fallback("europe"))
        try:
            out["a_shares"] = fa.result(timeout=12)
        except Exception:  # noqa: BLE001
            out["a_shares"] = {"indices": [], "breadth": {}, "turnover": {}}
        try:
            out["hk"] = fh.result(timeout=12)
        except Exception:  # noqa: BLE001
            out["hk"] = {"indices": []}
        for key, fut in (("us", fu), ("asia", fs), ("europe", fe)):
            try:
                out.setdefault("global", {})[key] = fut.result(timeout=12)
            except Exception:  # noqa: BLE001
                out.setdefault("global", {})[key] = []
    return out


def _has_data(out: Dict[str, Any]) -> bool:
    return bool(
        (out.get("a_shares") or {}).get("indices")
        or (out.get("hk") or {}).get("indices")
        or (out.get("global") or {}).get("us")
        or (out.get("global") or {}).get("asia")
        or (out.get("global") or {}).get("europe")
    )


def _adaptive_ttl() -> float:
    """按市场交易时段给 TTL：任一市场交易中 → 3s，全休市 → 30s（PRD §5.1.3 / §6.1.3）。

    状态机不可用（缺 tzdata 等）时降级为交易时段 TTL，绝不能因此让行情接口 500。
    """
    try:
        from services import session as SS
        return SS.quote_ttl(("a_shares", "hk", "us", "asia", "europe"))
    except Exception as e:  # noqa: BLE001
        log.debug("交易时段状态机不可用，TTL 降级为 %ss: %s", C.QUOTE_CACHE_TTL, e)
        return C.QUOTE_CACHE_TTL


def fetch_market_overview(ttl: Optional[float] = None) -> Dict[str, Any]:
    """仪表盘市场概览：A股 / 港股 / 全球（美股·亚太·欧洲）

    TTL 缓存 + singleflight：并发同 key 只发一次外网请求。
    仅当至少拿到一组有效数据时才写缓存，避免把失败结果缓存住。

    ttl=None（默认）→ 按交易时段自适应：交易中 3s / 休市 30s。
    """
    if ttl is None:
        ttl = _adaptive_ttl()
    val, is_stale = cache.get("market_overview", ttl, _fetch_market_overview_raw)
    if val is None:
        return {"fetched_at": now_iso(), "a_shares": {"indices": []},
                "hk": {"indices": []}, "global": {}, "is_stale": True,
                "ttl": ttl}
    val = dict(val)
    val["ttl"] = ttl
    if is_stale:
        val["is_stale"] = True
    return val


def fetch_indices() -> Dict[str, Any]:
    """沪深主要指数 + 恒生指数（保留 1.x 接口，供 pipeline 使用）"""
    out: Dict[str, Any] = {"fetched_at": now_iso(), "indices": {}, "breadth": {}}
    for row in EM.fetch_index_batch(MARKET_SECS["a_shares"]):
        out["indices"][row["name"]] = {
            "price": row["price"], "change_pct": row["change_pct"],
            "change": row["change"], "code": row["code"], "source": C.SRC_EASTMONEY,
        }
    for row in TC.fetch_index_batch({"hkHSI": "恒生指数", "hkHSTECH": "恒生科技指数"}):
        out["indices"][row["name"]] = {
            "price": row["price"], "change_pct": row["change_pct"],
            "change": row["change"], "code": row["code"], "source": C.SRC_TENCENT,
        }
    out["breadth"] = EM.fetch_breadth(MARKET_SECS["a_shares"])
    return out


def fetch_index_kline(market: str = "SH", code: str = "000001", days: int = 120) -> List[dict]:
    """指数日线，用于趋势判断"""
    return TC.fetch_kline(market, code, days)
