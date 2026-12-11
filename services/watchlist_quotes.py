"""自选池实时行情服务（PRD §6.2.1 字段集 / §6.2.3 5s 刷新技术约束）

职责：把「自选 (market, code) 列表」变成带实时字段 + 衍生字段 + 预测联动的行情包。

技术约束落地（§6.2.3）：
- **外网调用量**：腾讯批量接口 50 只/批 → ⌈N/50⌉ 次调用（fetch_quotes_batch 内部分批）
- **并发击穿**：TtlCache singleflight——同一 key 并发只发一次外网请求，其余等结果
- **非交易时段**：按「任一市场交易中」（session.any_trading）决定 TTL：交易中 3s / 休市 30s，
  并返回 next_refresh_sec 让前端降频
- **失败降级**：返回上一份快照 + is_stale=True + fetched_at（UI 标黄）；无快照时价格字段 None
- **衍生字段不另打外网**：振幅由快照 high/low/昨收算；量比(5/20)、5/20日涨幅
  走本地 klines 表（每日回补，T-1 口径，响应标 derived_as_of）；
  **涨速无可靠数据源 → None 如实标缺口**（分钟级历史价没有稳定公开源，不估算）
- **52 周高低单独取源**：日级统计量，10 分钟 TTL + singleflight，不跟 5s 轮询叠加

口径说明（防幻觉，2026-12-09 修正）：
- **52 周高低/位置必须与现价同口径（前复权）**。库内 klines 是后复权（茅台高点 10430），
  直接和现价 1524 并排展示是两个不可比的数；用 k=hfq末根/昨收 换算也不准
  （除权因子分段变化，实测低点误差 12.5%）。所以：
    1) 港/美股：腾讯快照自带 f[48]/f[49]（前复权），优先用；
    2) A 股/北交所：腾讯那两个位置是**涨跌停价**（P0-5），改取东财 f174/f175
       （实测与腾讯 qfq K 线 250 根 max(high)/min(low) 逐值吻合）；
    3) 两源都拿不到 → **None 如实标缺口，绝不拿 hfq 值顶替**。
  位置 = (现价 - 52周低) / (52周高 - 52周低) × 100，三者同为前复权口径。
- 量比、5/20 日涨幅是**比值**，复权口径不影响，仍走库内 hfq K 线（T-1，标 derived_as_of）
- 预测联动只取**最新一期** runs 的 predictions；不在当期池 → 无记录（前端显示 —）
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import config as C
import db as D
from services import session as SS
from services.providers import eastmoney as EM
from services.providers import tencent as TX
from services.providers.base import cache

log = logging.getLogger("watchlist_quotes")

# 衍生字段用的 K 线窗口：52 周 ≈ 250 交易日，多取一点容错
_DERIVED_BARS = 260

# 52 周高低的缓存 TTL：**日级统计量**，不需要跟着 5s 轮询走。
# 取 10 分钟：盘中除权因子结算后能及时更新，又不会把东财打成限流
# （东财 push2 是 IP 级限流，PRD §11.2.3 坑 10）。
W52_CACHE_TTL = 600
# 东财逐只详情并发度：礼貌限速由 base.http 全局保证（REQUEST_INTERVAL），
# 这里只控制同时在飞的请求数，避免 N 只自选把线程占满。
_W52_WORKERS = 4

# 市场 → session 键（any_trading 用）
_MARKET_SESSION_KEY = {"SH": "A", "SZ": "A", "BJ": "A", "HK": "HK", "US": "US", "KR": "KR"}


def _session_keys(pairs: List[Tuple[str, str]]) -> List[str]:
    keys: List[str] = []
    for m, _c in pairs:
        k = _MARKET_SESSION_KEY.get((m or "").upper())
        if k and k not in keys:
            keys.append(k)
    return keys or ["A"]


def _cache_key(pairs: List[Tuple[str, str]]) -> str:
    """缓存 key 与标的集合相关（排序去重），增删自选后自然换 key。"""
    uniq = sorted({(m.upper(), c.upper()) for m, c in pairs})
    return "wl_quotes:" + ",".join(f"{m}.{c}" for m, c in uniq)


def _fetch_raw(pairs: List[Tuple[str, str]]) -> Optional[Dict[str, dict]]:
    """外网批量快照。返回 { 'MARKET.CODE': quote }；全部失败返回 None（触发 stale 降级）。"""
    try:
        quotes = TX.fetch_quotes_batch(pairs)
    except Exception as e:  # noqa: BLE001
        log.warning("自选行情批量拉取失败: %s", e)
        return None
    if not quotes:
        return None
    out: Dict[str, dict] = {}
    for m, c in pairs:
        q = quotes.get(c) or quotes.get(c.upper()) or quotes.get(c.lower())
        if q:
            out[f"{m.upper()}.{c.upper()}"] = q
    return out or None


def _derived_one(kl: List[dict]) -> Dict[str, Any]:
    """单只标的的 K 线衍生字段（纯计算）。无 K 线 → 全 None，不估算。

    **只算比值类字段**（量比、5/20 日涨幅）——比值不受复权口径影响，用库内 hfq 安全。
    52 周高低/位置**不在这里算**：库内是 hfq，与不复权现价不同口径，
    改由 _week52_map（东财前复权）+ 快照（港美股）提供，见模块 docstring。
    """
    out: Dict[str, Any] = {"vol_ratio": None, "chg_5d": None, "chg_20d": None,
                           "derived_as_of": None}
    if not kl:
        return out
    closes = [k["close"] for k in kl if k.get("close") is not None]
    vols = [k["volume"] for k in kl if k.get("volume") is not None]
    if not closes:
        return out
    out["derived_as_of"] = kl[-1].get("date")
    if len(vols) >= 20:
        v5 = sum(vols[-5:]) / 5
        v20 = sum(vols[-20:]) / 20
        out["vol_ratio"] = round(v5 / v20, 2) if v20 > 0 else None
    if len(closes) >= 6:
        out["chg_5d"] = round((closes[-1] / closes[-6] - 1) * 100, 2)
    if len(closes) >= 21:
        out["chg_20d"] = round((closes[-1] / closes[-21] - 1) * 100, 2)
    return out


def _derived_map(pairs: List[Tuple[str, str]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """批量取 K 线衍生字段：**一次 IN 查询**替代逐只 SELECT（5s 轮询下 N+1 会放大库压）。

    每只取最近 _DERIVED_BARS 根（窗口函数按 market,code 分区倒序编号）。
    MySQL 8.0 支持 ROW_NUMBER；库不可达时返回空 map（衍生字段全 None，不阻塞行情）。
    """
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if not pairs:
        return out
    uniq = sorted({(m.upper(), c.upper()) for m, c in pairs})
    ph = ",".join(["(%s,%s)"] * len(uniq))
    params: List[Any] = []
    for m, c in uniq:
        params += [m, c]
    try:
        with D.get_conn() as conn:
            rows = D._rows(D._exec(conn, f"""
                SELECT market, code, `date`, close, volume, fq_type FROM (
                    SELECT market, code, `date`, close, volume, fq_type,
                           ROW_NUMBER() OVER (PARTITION BY market, code
                                              ORDER BY `date` DESC) AS rn
                      FROM klines
                     WHERE (market, code) IN ({ph})
                ) t WHERE rn <= %s
                ORDER BY market, code, `date`""", tuple(params) + (_DERIVED_BARS,)))
    except Exception as e:  # noqa: BLE001
        log.warning("自选衍生字段批量 K 线读取失败: %s", e)
        return out
    grouped: Dict[Tuple[str, str], List[dict]] = {}
    for r in rows:
        grouped.setdefault((r["market"], r["code"]), []).append(r)
    for key, kl in grouped.items():
        out[key] = _derived_one(kl)
    return out


def _week52_map(pairs: List[Tuple[str, str]],
                raw: Optional[Dict[str, dict]] = None) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """52 周高低（**前复权口径，与现价可比**）。返回 {(market, code): {high, low, source}}。

    取源优先级：
    1. 腾讯快照自带（港股 f[48]/f[49]、美股同布局）——零额外请求，直接用；
    2. 东财 f174/f175（A 股/北交所必须走这条：腾讯那两个位置是涨跌停价）——
       逐只详情，10 分钟 TTL + singleflight，并发度 _W52_WORKERS；
    3. 都拿不到 → 该标的**不出现在 map 里**（上层置 None，绝不拿库内 hfq 顶替）。

    东财是 IP 级限流源（PRD §11.2.3 坑 10），所以：
    - 缓存 key 按**单只**标的，不按整个集合——增删一只自选不会让其余全部重新拉；
    - 失败不写缓存（TtlCache 语义），下次轮询自然重试；熔断打开时直接短路返回空。
    """
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if not pairs:
        return out
    uniq = sorted({(m.upper(), c.upper()) for m, c in pairs})
    need_em: List[Tuple[str, str]] = []
    for m, c in uniq:
        q = (raw or {}).get(f"{m}.{c}") or {}
        hi, lo = q.get("w52_high"), q.get("w52_low")
        if hi is not None and lo is not None and hi > 0 and lo > 0 and hi >= lo:
            out[(m, c)] = {"high": hi, "low": lo, "source": C.SRC_TENCENT}
        else:
            need_em.append((m, c))
    if not need_em:
        return out

    def one(mc: Tuple[str, str]) -> Tuple[Tuple[str, str], Optional[dict]]:
        m, c = mc
        key = f"w52:{m}.{c}"

        def producer():
            r = EM.fetch_week52(m, c)
            return r or None      # 空结果不写缓存，下次重试

        val, _stale = cache.get(key, W52_CACHE_TTL, producer, stale_ok=True)
        return mc, val

    with ThreadPoolExecutor(max_workers=min(_W52_WORKERS, len(need_em))) as pool:
        for mc, val in pool.map(one, need_em):
            if val:
                out[mc] = val
    return out


def _fallback_currency(market: str) -> Optional[str]:
    """快照缺币种时按市场推断（美股 USD / 港股 HKD / 沪深北 CNY）。

    这是**制度事实**不是估算值：市场决定计价货币。韩国等未覆盖市场返回 None，
    前端显示「—」，不硬编一个币种上去。
    """
    return {"SH": "CNY", "SZ": "CNY", "BJ": "CNY",
            "HK": "HKD", "US": "USD"}.get((market or "").strip().upper())


def _merge_item(w: Dict[str, Any], raw: Optional[Dict[str, dict]],
                pred: Optional[Dict[str, Any]],
                derived: Optional[Dict[str, Any]] = None,
                week52: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """单只自选：管理字段 + 实时字段 + 衍生字段 + 52 周位置 + 预测联动。"""
    code, market = w["code"], w["market"]
    q = (raw or {}).get(f"{market.upper()}.{code.upper()}") or {}
    price = q.get("price")
    prev = q.get("prev_close")
    high, low = q.get("high"), q.get("low")
    # 振幅 = (最高-最低)/昨收 ×100（快照内可算，不依赖 K 线）
    amplitude = None
    if high is not None and low is not None and prev:
        amplitude = round((high - low) / prev * 100, 2)
    item: Dict[str, Any] = {
        # 管理字段
        "id": w["id"], "code": code, "market": market,
        "name": q.get("name") or w.get("name") or "",
        "note": w.get("note"), "sort_order": w.get("sort_order"),
        "created_at": w.get("created_at"), "group_ids": w.get("group_ids") or [],
        # 实时价格类
        "price": price, "prev_close": prev, "open": q.get("open"),
        "change": q.get("change"), "change_pct": q.get("change_pct"),
        "high": high, "low": low, "amplitude": amplitude,
        "speed": None,          # 涨速：无可靠分钟级源，如实标缺口（见模块 docstring）
        "volume": q.get("volume"), "amount_wan": q.get("amount_wan"),
        "turnover": q.get("turnover"),
        "mcap_float_yi": q.get("mcap_float_yi"), "mcap_yi": q.get("mcap_yi"),
        "pe_ttm": q.get("pe_ttm"), "pb": q.get("pb"),
        "quote_time": q.get("quote_time"),
        # 币种：美股 USD / 港股 HKD 与 A 股 CNY 的价格不可直接横比，
        # 混排自选池必须带币种标注，否则用户会把 $353 当成 ¥353。
        "currency": q.get("currency") or _fallback_currency(market),
        # 量/额/市值单位随市场变（A 股 手/万元/亿元；港美股 股/万本币/亿本币），
        # 前端据此标注口径，不能一律写「手」「亿元」。
        "volume_unit": q.get("volume_unit"),
        "amount_unit": q.get("amount_unit"),
        "mcap_unit": q.get("mcap_unit"),
        "has_quote": bool(q),
        # 预测联动（最新一期；不在池 → None）
        "pred_direction": (pred or {}).get("direction"),
        "pred_confidence": (pred or {}).get("confidence"),
        "pred_score": (pred or {}).get("composite_score"),
    }
    # 衍生字段（比值类）：本地 K 线 T-1，批量预取；未预取时单只兜底
    if derived is None:
        derived = _derived_map([(market, code)]).get((market.upper(), code.upper()))
    item.update(derived or _derived_one([]))

    # 52 周高低/位置：**必须与现价同口径（前复权）**。
    # 快照自带（港美股）→ 东财 f174/f175（A 股/北交所）→ 都没有就 None。
    # **绝不拿库内 hfq 值顶替**：茅台 hfq 高 10430 与现价 1524 并排展示是假数。
    if week52 is None:
        week52 = _week52_map([(market, code)], raw).get((market.upper(), code.upper()))
    w52 = week52 or {}
    hi, lo = w52.get("high"), w52.get("low")
    item["w52_high"], item["w52_low"] = hi, lo
    item["w52_source"] = w52.get("source")     # 缺口时 None，前端据此显示 —
    item["pos_52w"] = (round((price - lo) / (hi - lo) * 100, 1)
                       if price is not None and hi is not None and lo is not None and hi > lo
                       else (50.0 if hi is not None and lo is not None and hi == lo else None))
    return item


def get_watchlist_quotes(pairs: List[Tuple[str, str]]) -> Dict[str, Any]:
    """行情包：{quotes: {'M.CODE': {...}}, fetched_at, is_stale, next_refresh_sec, trading}

    - TTL 按市场状态：交易中 3s / 休市 30s（singleflight 防击穿）
    - 外网失败 → 上一份快照 + is_stale=True；从未成功过 → quotes={} + is_stale=True
    - fetched_at 是**快照实际拉取时间**（stale 时是旧时间，UI 据此标黄）
    """
    keys = _session_keys(pairs)
    trading = SS.any_trading(keys)
    # PRD §9.2：刷新间隔可配（默认 5s）。TTL 必须小于前端轮询间隔，
    # 否则每轮都命中旧缓存白拉；取 min(配置间隔-2, 默认 3s)。
    # 下限 0：QUOTE_CACHE_TTL=0 是「禁用缓存」语义（验收/压测用），不能被钳成 1。
    refresh = int(C.load_system_config()["watch_refresh_sec"])
    ttl = max(0, min(C.QUOTE_CACHE_TTL, refresh - 2)) if trading else C.QUOTE_CACHE_TTL_IDLE
    key = _cache_key(pairs)

    def producer():
        raw = _fetch_raw(pairs)
        if raw is None:
            return None
        return {"quotes": raw, "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    val, stale = cache.get(key, ttl, producer, stale_ok=True)
    if val is None:
        val = {"quotes": {}, "fetched_at": None}
        stale = True
    return {"quotes": val["quotes"], "fetched_at": val.get("fetched_at"),
            "is_stale": bool(stale), "next_refresh_sec": refresh if trading else 30,
            "trading": trading}


def build_items(watches: List[Dict[str, Any]],
                pack: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把自选记录列表 + 行情包合成 API items（含预测联动）。

    pack 缺省时现拉（GET /api/watchlist 全量路径）；轻量轮询路径复用同一 pack。
    """
    pairs = [(w["market"], w["code"]) for w in watches]
    if pack is None:
        pack = get_watchlist_quotes(pairs)
    preds = D.latest_predictions_map(pairs)
    derived = _derived_map(pairs)
    w52 = _week52_map(pairs, pack["quotes"])
    items = [_merge_item(w, pack["quotes"],
                         preds.get((w["market"].upper(), w["code"].upper())),
                         derived.get((w["market"].upper(), w["code"].upper())),
                         w52.get((w["market"].upper(), w["code"].upper())))
             for w in watches]
    return {"items": items, "fetched_at": pack["fetched_at"],
            "is_stale": pack["is_stale"], "next_refresh_sec": pack["next_refresh_sec"],
            "trading": pack["trading"]}


# 轻量轮询只回价格类字段（PRD §6.2.4 /api/watchlist/quotes），减小 5s 轮询响应体
_QUOTE_FIELDS = ("price", "prev_close", "open", "change", "change_pct", "high", "low",
                 "amplitude", "volume", "amount_wan", "turnover", "quote_time", "has_quote",
                 # 币种/单位是**口径元数据**，轮询也必须带：否则首屏标了 $、
                 # 5s 后轮询覆盖成裸数字，用户看到的口径会来回跳。
                 "currency", "volume_unit", "amount_unit", "mcap_unit")


def slim_quotes(pack: Dict[str, Any],
                watches: List[Dict[str, Any]]) -> Dict[str, Any]:
    out = []
    for w in watches:
        q = (pack["quotes"] or {}).get(f"{w['market'].upper()}.{w['code'].upper()}") or {}
        row = {"id": w["id"], "code": w["code"], "market": w["market"]}
        price, prev = q.get("price"), q.get("prev_close")
        high, low = q.get("high"), q.get("low")
        row["amplitude"] = (round((high - low) / prev * 100, 2)
                            if high is not None and low is not None and prev else None)
        for f in _QUOTE_FIELDS:
            if f != "amplitude":
                row[f] = q.get(f)
        # 无行情时也要有币种（按市场制度事实），否则该行币种列忽有忽无
        row["currency"] = row.get("currency") or _fallback_currency(w["market"])
        row["has_quote"] = bool(q)
        out.append(row)
    return {"items": out, "fetched_at": pack["fetched_at"], "is_stale": pack["is_stale"],
            "next_refresh_sec": pack["next_refresh_sec"], "trading": pack["trading"]}