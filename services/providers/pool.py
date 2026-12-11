"""跨源合并：热股池构建 + 市场概览（缓存 / singleflight / 降级）

这两块不属于任何单一数据源，所以独立于 providers。

关键设计（PRD §5.1 / §6.1.3 / §11.2.3 坑 10）：
- 市场概览走 **TTL 缓存 + singleflight**：前端 5s 轮询不叠加外网调用
- 指数**腾讯为主、东财为辅**（P2-2）：东财被封时全站不能跟着瘸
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
from services.providers.base import breaker, cache, now_iso

log = logging.getLogger("providers.pool")

# 东财实时行情的 host（熔断按 host 维度，这里要与 eastmoney 实际请求的域名一致）
EM_QUOTE_HOST = "push2.eastmoney.com"


def em_quote_available() -> bool:
    """东财实时行情现在值不值得请求（熔断已开就别发）。

    用 `breaker.peek()` 而不是 `allow()`：peek 是**只读**的，不消耗 half_open
    试探名额——试探名额要留给真正没法绕过的请求（成交额、涨跌家数只能问东财）。
    """
    ok, reason = breaker.peek(EM_QUOTE_HOST)
    if not ok:
        log.debug("东财实时行情熔断中，跳过请求：%s", reason)
    return ok


# ============================================================
# 热股池
# ============================================================

def build_stock_pool() -> Dict[str, Any]:
    """合并 A 股 + 港股热股，去重，标注来源与抓取时间。

    规则：
    - A 股：东财人气榜 TOP100 ∪ 同花顺热股 TOP100
    - 港股：东财成交额榜 TOP100 ∪ 涨幅榜 TOP50（人气榜不覆盖港股，如实标注为热度代理）
    - 去重：同一市场内按代码去重，保留排名靠前/来源更多的记录，合并来源

    返回（**pipeline 与报告生成的最终契约，改字段必须同步 run_pipeline.py**）：
        {
          fetched_at: str,
          pool:       List[dict],   # pool_a + pool_hk 合并列表，逐只带 code/market/name/sources
          stats:      {merged_a, merged_hk, total},
          pool_a:     List[dict],   # 分市场视图（报告细分展示用）
          pool_hk:    List[dict],
          counts:     {a, hk},      # 1.x 兼容字段
          notes:      List[str],    # 降级说明（如"东财人气榜不可用"）
        }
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
    if any("延时行情" in d for s in pool_hk for d in (s.get("sources_detail") or [])):
        notes.append("港股榜降级到延时行情域名（约滞后 15 分钟），收盘后排序与实时一致")
    notes.append("港股为成交额/涨幅榜代理口径（人气榜不覆盖港股）")

    stocks = pool_a + pool_hk
    return {
        "fetched_at": fetched_at,
        # pipeline / 报告共用的统一契约：`pool` 是合并后的标的列表，`stats` 是台账口径。
        # （M0 抽 provider 时只回了 pool_a/pool_hk/counts，调用方 run_pipeline 读
        #   pool["pool"] 直接 KeyError，全流程一次都没跑通——契约必须留在这里单点定义）
        "pool": stocks,
        "stats": {"merged_a": len(pool_a), "merged_hk": len(pool_hk), "total": len(stocks)},
        "pool_a": pool_a,
        "pool_hk": pool_hk,
        "counts": {"a": len(pool_a), "hk": len(pool_hk)},
        "notes": notes,
    }


# ============================================================
# 市场概览
# ============================================================

# 大盘预测要单独取 K 线的指数：名称 → (东财 secid, 交易所前缀)。
# 原先在 1.x 的 scrapers.py 里，M0 拆 provider 时随文件一起没了，但
# run_pipeline 步骤 5 仍在用（`S.INDEX_SECMAP`）→ 全流程 AttributeError。
INDEX_SECMAP = {
    "上证指数": ("1.000001", "SH"),
    "深证成指": ("0.399001", "SZ"),
    "创业板指": ("0.399006", "SZ"),
    "沪深300": ("1.000300", "SH"),
}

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

# 日线接口（push2his）与实时接口（push2）的 secid 市场前缀**不完全一致**。
#
# 2026-12-11 实测：恒生科技的实时快照走 `100.HSTECH` 正常，但同 secid 拉日线
# (`fetch_index_daily_klines`) 返回空；换成 `124.HSTECH` 立刻拿到完整日线。
# 港股其它指数（HSI / HSCEI）两个前缀都能取，只有 HSTECH 有这个坑。
# 用途：仅日线口径（`deploy/sync_index_daily.py` 回补）改写 secid，实时链路不受影响，
# 落库的 `code` 仍是 `HSTECH`，与首页卡片、`index_daily` 查询口径保持一致。
KLINE_SECID = {
    "100.HSTECH": "124.HSTECH",
}


# 腾讯兜底代码（东财被限流时用）
#
# 2026-12-11 实测（P0-4 排查）：腾讯只认下面这些全球指数代码，
# `jpN225 / krKS11 / sgSTI / inSENSEX / deDAX / frFCHI / ukFTSE` **全部无返回**，
# 唯一可用的是 `ukUKX`（富时100）、`hkHSCEI`（国企指数）。
# 所以"东财挂了就靠腾讯"只对 A股/港股/美股/英股成立，亚太与德法**没有实时备源** ——
# 这部分由 services/indices.py 的 index_daily 兜底（标 is_stale，不让卡片消失）。
TENCENT_FALLBACK = {
    "us": {"usDJI": "道琼斯", "usIXIC": "纳斯达克", "usINX": "标普500"},
    "hk": {"hkHSI": "恒生指数", "hkHSTECH": "恒生科技", "hkHSCEI": "国企指数"},
    "a_shares": {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指"},
    "europe": {"ukUKX": "英国富时100"},
}


INDEX_GROUPS = ("a_shares", "hk", "us", "asia", "europe")


def _fetch_indices_batched(groups: List[str]) -> Dict[str, List[Dict]]:
    """按分组取指数，但**腾讯只发一次、东财也只发一次**（P2-2）。

    为什么要批量：一次首页刷新原本要发 5 次腾讯 + 6 次东财，共 11 个请求。
    对端的礼貌间隔是 0.12s，11 个请求就是 1.2s 的硬地板——首页慢不是因为网络慢，
    是因为我们自己把请求排成了长队。合并成「腾讯 1 次 + 东财 1 次」后
    实测 1.2s → 0.5s，且**打在限流源上的请求数从 6 降到 3**（腾讯 1 + 成交额 1 +
    涨跌家数 1），这才是限流治理该做的事：少发，而不是失败后重发。

    降级顺序（腾讯为主、东财为辅）的理由：
    - 东财 push2 是 IP 级限流，一被封整个域名秒断；它一封，全站 19 张卡片都要走
      "请求→失败→重试→熔断"的长路径，用户看到的就是首页变慢。
    - 腾讯 qt.gtimg.cn 没这个毛病，实测 0.2s 返回、字段齐（开高低收/涨跌/时间）。
      它的问题只是偶尔吐 0，而 0 已由 `indices._px()` 归一到 None，再由
      index_daily 兜底（P0-4 / P0-5），不会把假 0 端给用户。
    - 让"稳定的源"当辅、"会被封的源"当主，是本末倒置。

    东财只在腾讯覆盖不到时才被问（科创50 / 沪深300 / 纳斯达克100 / 亚太 4 个 /
    德法 2 个，见 TENCENT_FALLBACK 注释）；熔断打开期间**一次都不发**。
    """
    wanted = [g for g in groups if g in MARKET_SECS]

    # 1) 腾讯：多个分组的 symbol 拼成一次请求（qt.gtimg.cn 支持逗号批量）
    tc_codes: Dict[str, str] = {}
    for g in wanted:
        tc_codes.update(TENCENT_FALLBACK.get(g, {}))
    by_name: Dict[str, Dict] = {}
    if tc_codes:
        for r in TC.fetch_index_batch(tc_codes):
            by_name.setdefault(r["name"], r)

    # 2) 东财：只补真正缺的名字，所有分组拼成一次请求
    em_secids: Dict[str, str] = {}
    for g in wanted:
        for sid, nm in MARKET_SECS[g].items():
            if nm not in by_name:
                em_secids[sid] = nm
    if em_secids and em_quote_available():
        for r in EM.fetch_index_batch(em_secids):
            by_name.setdefault(r["name"], r)      # 东财可能多吐，按名字去重

    # 3) 按各组固定的名字表切回去（顺序即前端卡片顺序，不能靠 dict 插入序）
    return {g: [by_name[nm] for nm in MARKET_SECS[g].values() if nm in by_name]
            for g in wanted}


def _indices_with_fallback(group: str) -> List[Dict]:
    """单分组版本（1.x 接口 / fetch_indices 用），逻辑与批量版完全同一份实现。"""
    return _fetch_indices_batched([group]).get(group, [])


def _fetch_turnover() -> Dict[str, Any]:
    """两市成交额（沪市 + 深证综指），只有东财有。熔断中直接跳过。"""
    if not em_quote_available():
        return {}
    rows = EM.fetch_index_batch(MARKET_SECS["a_turnover"])
    sh_amt = next((r["amount_yi"] for r in rows if r.get("code") == "000001"), None)
    sz_amt = next((r["amount_yi"] for r in rows if r.get("code") == "399106"), None)
    if sh_amt is None or sz_amt is None:
        return {}
    return {
        "total_yi": round((sh_amt + sz_amt) / 1e8, 1),
        "sh_yi": round(sh_amt / 1e8, 1),
        "sz_yi": round(sz_amt / 1e8, 1),
    }


def _fetch_breadth() -> Dict[str, Any]:
    """涨跌家数，只有东财有。熔断中直接跳过。"""
    if not em_quote_available():
        return {}
    return EM.fetch_breadth(MARKET_SECS["a_shares"])


def _fetch_market_overview_raw() -> Dict[str, Any]:
    """并行拉取（无缓存）：指数批量 1 路 + 成交额 / 涨跌家数各 1 路。

    三条路互不依赖，并行后总耗时 ≈ max(腾讯+东财指数, 成交额, 家数)，
    而不是三者相加。

    **不能用 `with ThreadPoolExecutor(...)`**（2026-12-11 实测踩坑）：
    上下文管理器退出时会 `shutdown(wait=True)`，把已经"超时放弃"的任务重新等回来——
    `fut.result(timeout=12)` 到点抛 TimeoutError 是对的，但紧接着退出 with 块
    又要等那个挂住的 HTTP 请求自己超时（15s），于是"12s 超时"变成 15.6s 实际耗时。
    首页接口必须**到点就走**：显式 `shutdown(wait=False)`，让掉队的请求留在后台自生自灭。
    """
    out: Dict[str, Any] = {"fetched_at": now_iso()}
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        fidx = pool.submit(_fetch_indices_batched, list(INDEX_GROUPS))
        fturn = pool.submit(_fetch_turnover)
        fbr = pool.submit(_fetch_breadth)
        try:
            idx = fidx.result(timeout=12)
        except Exception as e:  # noqa: BLE001
            log.warning("指数批量拉取失败(%s)：%s", type(e).__name__, e)
            idx = {}
        try:
            turnover = fturn.result(timeout=12)
        except Exception:  # noqa: BLE001
            turnover = {}
        try:
            breadth = fbr.result(timeout=12)
        except Exception:  # noqa: BLE001
            breadth = {}
    finally:
        pool.shutdown(wait=False)

    out["a_shares"] = {"indices": idx.get("a_shares") or [],
                       "breadth": breadth, "turnover": turnover}
    out["hk"] = {"indices": idx.get("hk") or []}
    out["global"] = {
        "us": idx.get("us") or [],
        "asia": idx.get("asia") or [],
        "europe": idx.get("europe") or [],
    }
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
    """沪深主要指数 + 恒生指数（保留 1.x 接口，供 pipeline 使用）

    P2-2：与首页指数栏同一套降级顺序（腾讯为主、东财补缺），避免
    "pipeline 走一条链、页面走另一条链"导致两边看到的指数不一致。
    """
    out: Dict[str, Any] = {"fetched_at": now_iso(), "indices": {}, "breadth": {}}
    for row in _indices_with_fallback("a_shares"):
        out["indices"][row["name"]] = {
            "price": row["price"], "change_pct": row["change_pct"],
            "change": row["change"], "code": row["code"],
            "source": row.get("source") or C.SRC_TENCENT,
        }
    for row in TC.fetch_index_batch({"hkHSI": "恒生指数", "hkHSTECH": "恒生科技指数"}):
        out["indices"][row["name"]] = {
            "price": row["price"], "change_pct": row["change_pct"],
            "change": row["change"], "code": row["code"], "source": C.SRC_TENCENT,
        }
    if em_quote_available():
        out["breadth"] = EM.fetch_breadth(MARKET_SECS["a_shares"])
    return out


def fetch_index_kline(market: str = "SH", code: str = "000001", days: int = 120) -> List[dict]:
    """指数日线，用于趋势判断。

    走 `TC.fetch_index_kline`（`kline/kline` 接口）——**不能用 `TC.fetch_kline`**：
    腾讯的 `fqkline` 是个股复权接口，对指数返回 `data=None`，会静默拿到空列表，
    导致大盘预测的"5日/20日涨跌幅、MA20/MA60"全部缺失且不报错。
    """
    return TC.fetch_index_kline(market, code, days)
