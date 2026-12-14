"""烟蒂股每日筛选（docs/需求-烟蒂股每日筛选.md）

三个硬条件：
  A 连续现金分红 ≥ N 年（默认 10）：A 股按除权除息日年度，港股按 ASSIGN_PERIOD 财报年度
  B 股息率 > 阈值（默认 3%）：TTM 每股现金分红 ÷ 当日收盘价
  C 盈利质量同行领先（默认组内前 1/3）：一般行业用 毛利率 + 净利率；
    金融分组（银行/保险/证券/多元金融）用 加权 ROE + 净利率

数据源约束（2026-12-11 生产机实测）：
  - 阿里云机房访问 `push2/push2his` 被 IP 级拦截，本模块只用
    `datacenter-web` / `datacenter.eastmoney.com/securities` / `push2delay2`（clist）
  - 港股没有批量分红/财务接口，必须逐只查 → 用 `dividend_history` 本地缓存，
    冷启动回填一次，之后每日只补缺失与近 30 天新增

红线：缺失数据一律不入选并如实记入 stage 统计，绝不估算、不填充。
"""
from __future__ import annotations

import bisect
import json
import logging
import re
import statistics
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import quote

import config as C
import db as D
from services.providers.base import http, now_iso, to_float
from services.providers.eastmoney import (
    STOCK_LIST_FS,
    _fetch_clist,
    _norm_list_date,
)

log = logging.getLogger("value_screen")

_DC_WEB = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_DC_SEC = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
_HEADERS = {"User-Agent": C.USER_AGENT, "Referer": "https://data.eastmoney.com/"}

# 金融行业关键词：毛利率口径不适用，改用加权 ROE + 净利率（需求 §2.1-C）
_FIN_KEYWORDS = ("银行", "保险", "证券", "多元金融")
_WEIGHTS = (0.4, 0.2, 0.2, 0.2)     # 股息率 / 连续年数 / 毛利率或ROE / 净利率
_PAGE_SLEEP = 0.25
_HK_YEAR_RE = re.compile(r"(\d{4})")
# 港股派息文本变体极多，必须按优先级取「港元口径」金额：
#   每股派息5.3元 / 每股派港元0.78元 / 每股派美元0.1元(相当于港币0.784元)
#   汇率说明里的「港币7.75485元」不是每股金额，所以只认「相当于港币」与「派港币/港元」
_HK_DPS_EQUIV_RE = re.compile(r"相当于港币\s*([\d.]+)")
_HK_DPS_HKD_RE = re.compile(r"派\s*(?:港元|港币)\s*([\d.]+)")
_HK_DPS_PLAIN_RE = re.compile(r"派息?\s*([\d.]+)")
_HK_FOREIGN_RE = re.compile(r"人民币|美元|英镑|新台币|日圆|欧元")
_A_MARKET_BY_CODE = {"SH": "SH", "SZ": "SZ", "BJ": "BJ"}
_A_MARKETS = ("SH", "SZ", "BJ")
# 同行样本不足、降级为中位数门槛时，另行复核盈利绝对水平：
# 港股没有批量财务接口，同行池只含通过分红门槛的候选，单靠「组内中位数」会放进弱盈利股。
_FLOOR_ROE = 6.0
_FLOOR_NM = 5.0
# TTM 分红超过上一完整年度该倍数 → 疑似特别分红，股息率需复核
# （1.5 倍会把正常提息的公司也标上——茅台/紫金 1.5~1.6 倍属常态增长，2.0 起才是异常）
_SPECIAL_RATIO = 2.0


# ============================================================
# 1. 参数与通用请求
# ============================================================

def params_from_config(cfg: Optional[dict] = None) -> Dict[str, Any]:
    c = cfg or C.load_system_config()
    return {
        "yield_min": float(c.get("value_screen_yield_min", 3.0)),
        "div_years": int(c.get("value_screen_div_years", 10)),
        "peer_pct": float(c.get("value_screen_peer_pct", 66.7)),
        "peer_min": int(c.get("value_screen_peer_min", 5)),
        "turnover_a": float(c.get("value_screen_turnover_a", 3000.0)) * 10000,
        "turnover_hk": float(c.get("value_screen_turnover_hk", 1000.0)) * 10000,
        "intraday_factor": float(c.get("value_screen_intraday_factor", 0.3)),
        "weights": _WEIGHTS,
    }


def _get_json(url: str) -> Optional[dict]:
    data = http.get(url, headers=_HEADERS, timeout=25, retries=2)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None
    return data if isinstance(data, dict) else None


def _datacenter(base: str, report: str, flt: str, page: int = 1, size: int = 500,
                sort_columns: str = "") -> Tuple[List[dict], int]:
    q = (f"?reportName={report}&columns=ALL&pageSize={size}&pageNumber={page}"
         f"&source=WEB&client=WEB")
    if flt:
        q += f"&filter={quote(flt)}"
    if sort_columns:
        q += f"&sortColumns={sort_columns}&sortTypes=-1"
    for attempt in (1, 2, 3):
        try:
            j = _get_json(base + q)
        except Exception as e:          # noqa: BLE001  超时/断连都重试
            log.warning("datacenter %s 第 %s 页失败（第 %s 次）：%s",
                        report, page, attempt, e)
            j = None
        if isinstance(j, dict) and (j.get("success", True) or j.get("result") is not None):
            res = j.get("result") or {}
            return (res.get("data") or []), int(res.get("pages") or 0)
        if attempt < 3:
            time.sleep(attempt * 2)
    raise RuntimeError(f"datacenter 请求失败 {report} 第 {page} 页（已重试 3 次）")


def _datacenter_all(base: str, report: str, flt: str, size: int = 500,
                    sort_columns: str = "", max_pages: int = 400) -> List[dict]:
    """翻页抓全量；任一页失败或页数对不上直接抛错——静默截断会让筛选结果整体失真。"""
    out: List[dict] = []
    page, pages = 1, None
    while page <= max_pages:
        rows, pages = _datacenter(base, report, flt, page, size, sort_columns)
        out.extend(rows)
        if pages and page >= pages:
            return out
        if not rows:
            if pages and page < pages:
                raise RuntimeError(f"{report} 第 {page} 页返回空但总页数 {pages}，疑似接口限流")
            return out
        page += 1
        time.sleep(_PAGE_SLEEP)
    raise RuntimeError(f"{report} 超过最大翻页数 {max_pages}（总页数 {pages}），拒绝用不完整数据筛选")


# ============================================================
# 2. 阶段 1：批量行情（clist / push2delay2）
# ============================================================

def _clean_name(raw: Any, mkt: str) -> str:
    """东财给 A 股名称里的对齐空格（「五 粮 液」「鲁  泰Ａ」）要清掉；港股英文名保留词间距。"""
    s = " ".join(str(raw or "").split())
    return s.replace(" ", "") if mkt in _A_MARKETS else s


def fetch_quotes(market_key: str, max_pages: int = 120) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """{(market, code): {close, prev_close, turnover, mcap, name, list_date}}

    收盘后运行时 `f2` 即当日收盘价，作为股息率定价基准；`f2` 缺失（停牌/无报价）
    退回 `f18` 昨收并在 `price_basis` 标注，绝不拿 0 当价格。
    """
    fs = STOCK_LIST_FS.get(market_key.upper())
    if not fs:
        return {}
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    page = 1
    while page <= max_pages:
        # 按代码升序翻页：按价格/涨幅排序会随行情变动导致翻页错位丢股
        q = (f"?pn={page}&pz=100&po=0&np=1&fltt=2&invt=2&fid=f12&fs={fs}"
             f"&fields=f2,f6,f12,f13,f14,f18,f20,f26")
        data, _delayed = _fetch_clist(q)
        if not data:
            break
        diff = data.get("diff") or []
        if not diff:
            break
        for it in diff:
            code = str(it.get("f12") or "").strip()
            if not code:
                continue
            f13 = it.get("f13")
            if f13 == 116:
                mkt, code = "HK", code.zfill(5)
            elif f13 == 1:
                mkt = "SH"
            elif f13 == 0:
                from services.providers.tencent import infer_a_market
                mkt = infer_a_market(code)
            else:
                continue
            last = to_float(it.get("f2"))
            prev = to_float(it.get("f18"))
            close, basis = (last, "close") if last else (prev, "prev_close")
            if not close:
                continue
            out[(mkt, code)] = {
                "close": close, "prev_close": prev, "price_basis": basis,
                "turnover": to_float(it.get("f6")), "mcap": to_float(it.get("f20")),
                "name": _clean_name(it.get("f14"), mkt),
                "list_date": _norm_list_date(it.get("f26")),
            }
        total = int(data.get("total") or 0)
        if total and page * 100 >= total:
            break
        page += 1
        time.sleep(_PAGE_SLEEP)
    return out


# ============================================================
# 3. 阶段 2：分红（A 股批量 / 港股逐只 + 本地缓存）
# ============================================================

def fetch_a_dividends(start_year: int, ttm_since: str) -> Tuple[List[dict], Dict[Tuple[str, str], Dict[int, float]], Dict[Tuple[str, str], float]]:
    """A 股全市场分红明细 → (缓存行, {键: {年度: dps}}, {键: TTM dps})"""
    rows = _datacenter_all(_DC_WEB, "RPT_SHAREBONUS_DET",
                           f"(EX_DIVIDEND_DATE>='{start_year}-01-01')", size=500)
    cache: List[dict] = []
    years: Dict[Tuple[str, str], Dict[int, float]] = {}
    ttm: Dict[Tuple[str, str], float] = {}
    fetched = now_iso()[:19].replace("T", " ")
    for r in rows:
        secucode = str(r.get("SECUCODE") or "")
        code = str(r.get("SECURITY_CODE") or "").strip()
        if "." not in secucode or not code:
            continue
        mkt = _A_MARKET_BY_CODE.get(secucode.split(".")[-1].upper())
        if not mkt:
            continue
        ex = str(r.get("EX_DIVIDEND_DATE") or "")[:10]
        if not ex:
            continue
        bonus = to_float(r.get("PRETAX_BONUS_RMB"))    # 每 10 股派 X 元（税前）
        if not bonus or bonus <= 0:
            continue                                   # 只送转不派现 → 不算现金分红
        dps = bonus / 10.0
        key = (mkt, code)
        years.setdefault(key, {})
        years[key][int(ex[:4])] = years[key].get(int(ex[:4]), 0.0) + dps
        if ex >= ttm_since:
            ttm[key] = ttm.get(key, 0.0) + dps
        cache.append({
            "code": code, "market": mkt, "year": int(ex[:4]), "ex_date": ex,
            "year_basis": "ex_date", "dps": round(dps, 6), "dps_hkd": None,
            "currency": "CNY", "plan_text": str(r.get("ASSIGN_DETAIL") or r.get("PLAN_EXPLAIN") or "")[:255],
            "progress": str(r.get("ASSIGN_PROGRESS") or "")[:32],
            "source": "RPT_SHAREBONUS_DET", "fetched_at": fetched,
        })
    return cache, years, ttm


def fetch_hk_dividends(code: str, ttm_since: str) -> Tuple[List[dict], Dict[int, float], float]:
    """单只港股分红 → (缓存行, {财报年度: dps}, TTM dps)

    - 年度取 `ASSIGN_PERIOD`（如「2025末期」→ 2025），一年多次分红累加
    - dps 必须折算成港元才能与港元股价相除：`PLAN_EXPLAIN` 里优先取「港元X元」，
      其次「每股派息X元」（港股默认派港元）；只给人民币/美元且无港元折算的如实跳过
    - 只认已实施（IS_DIVIDEND=1 且进度含「实施」）
    - 不能带 sortColumns：该报表不接受排序字段，带上会整页返回空
    """
    rows = _datacenter_all(_DC_SEC, "RPT_HKF10_INFO_DIVIDEND",
                           f'(SECUCODE="{code}.HK")', size=100, max_pages=4)
    cache: List[dict] = []
    years: Dict[int, float] = {}
    ttm = 0.0
    fetched = now_iso()[:19].replace("T", " ")
    for r in rows:
        if str(r.get("IS_DIVIDEND")) != "1":
            continue
        if "实施" not in str(r.get("ASSIGN_PROGRESS") or ""):
            continue
        ex = str(r.get("EX_DIVIDEND_DATE") or "")[:10]
        ym = _HK_YEAR_RE.search(str(r.get("ASSIGN_PERIOD") or ""))
        if not ex or not ym:
            continue
        plan = str(r.get("PLAN_EXPLAIN") or "")
        dm = _HK_DPS_EQUIV_RE.search(plan) or _HK_DPS_HKD_RE.search(plan)
        if not dm and not _HK_FOREIGN_RE.search(plan):
            dm = _HK_DPS_PLAIN_RE.search(plan)     # 纯港元派息，如「每股派息5.3元」
        dps = float(dm.group(1)) if dm else None
        if not dps or dps <= 0:
            continue
        year = int(ym.group(1))
        years[year] = years.get(year, 0.0) + dps
        if ex >= ttm_since:
            ttm += dps
        cache.append({
            "code": code, "market": "HK", "year": year, "ex_date": ex,
            "year_basis": "assign_period", "dps": round(dps, 6), "dps_hkd": round(dps, 6),
            "currency": "HKD", "plan_text": plan[:255],
            "progress": str(r.get("ASSIGN_PROGRESS") or "")[:32],
            "source": "RPT_HKF10_INFO_DIVIDEND", "fetched_at": fetched,
        })
    return cache, years, ttm


# ============================================================
# 4. 阶段 3：财务（A 股批量年报 / 港股逐只主要指标）
# ============================================================

def latest_a_report_date(today: Optional[date] = None) -> Optional[str]:
    """最新可得的 A 股年报报告期：从去年年报往前试，取第一个有数据的。"""
    y = (today or date.today()).year
    for cand in (f"{y - 1}-12-31", f"{y - 2}-12-31"):
        rows, _pages = _datacenter(_DC_WEB, "RPT_LICO_FN_CPD",
                                   f"(REPORTDATE='{cand}')", 1, 1)
        if rows:
            return cand
    return None


def fetch_a_financials(report_date: str, max_pages: int = 40) -> Dict[str, Dict[str, Any]]:
    rows = _datacenter_all(_DC_WEB, "RPT_LICO_FN_CPD", f"(REPORTDATE='{report_date}')",
                           size=500, max_pages=max_pages)
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if not code:
            continue
        revenue = to_float(r.get("TOTAL_OPERATE_INCOME"))
        profit = to_float(r.get("PARENT_NETPROFIT"))
        gross = to_float(r.get("XSMLL"))
        net = (profit / revenue * 100) if revenue and profit is not None else None
        out[code] = {
            "revenue": revenue, "profit": profit, "gross_margin": gross,
            "net_margin": net, "roe": to_float(r.get("WEIGHTAVG_ROE")),
            "report_date": report_date, "basis": "annual",
        }
    return out


def fetch_hk_financials(code: str) -> Dict[str, Any]:
    """港股最新主要指标（RPT_HKF10_FN_MAININDICATOR）。

    - 该报表覆盖银行/保险（GMAININDICATOR 只有部分个股有数据），且接受
      sortColumns=REPORT_DATE 倒序；分红报表则不接受排序字段
    - 优先取年报（REPORT_DATE 月份=12）：中报/三季报的 ROE 是期间值，跨股不可比
    - `ORG_TYPE`（一般企业/银行/保险…）用于校正金融分组，比行业名更可靠
    """
    rows, _pages = _datacenter(_DC_SEC, "RPT_HKF10_FN_MAININDICATOR",
                               f'(SECUCODE="{code}.HK")', 1, 8, sort_columns="REPORT_DATE")
    if not rows:
        return {}
    pick = next((r for r in rows if str(r.get("REPORT_DATE") or "")[5:7] == "12"), rows[0])
    gross = to_float(pick.get("GROSS_PROFIT_RATIO"))
    net = to_float(pick.get("NET_PROFIT_RATIO"))
    roe = to_float(pick.get("ROE_AVG"))
    if gross is None and net is None and roe is None:
        return {}
    rd = str(pick.get("REPORT_DATE") or "")[:10]
    return {
        "revenue": to_float(pick.get("OPERATE_INCOME")),
        "profit": to_float(pick.get("HOLDER_PROFIT")),
        "gross_margin": gross, "net_margin": net, "roe": roe,
        "report_date": rd, "basis": "annual" if rd[5:7] == "12" else "interim",
        "org_type": pick.get("ORG_TYPE"),
    }


# ============================================================
# 5. 阶段 4：分位、打分、成榜
# ============================================================

def _pct_rank(sorted_vals: Sequence[float], v: Optional[float]) -> Optional[float]:
    """组内分位（0~100）：严格小于的比例 + 并列值取中，避免同值股票排名跳变。"""
    if v is None or not sorted_vals:
        return None
    lo = bisect.bisect_left(sorted_vals, v)
    hi = bisect.bisect_right(sorted_vals, v)
    return round((lo + hi) / 2.0 / len(sorted_vals) * 100, 2)


def _contiguous(year_map: Dict[int, float], window: Sequence[int]) -> Tuple[bool, int]:
    """窗口内是否年年有分红；并回推连续年数（可超过窗口长度）。"""
    ok = all(year_map.get(y, 0) > 0 for y in window)
    n = 0
    for y in sorted(window, reverse=True):
        if year_map.get(y, 0) > 0:
            n += 1
        else:
            break
    if ok:
        y = min(window) - 1
        while year_map.get(y, 0) > 0:
            n += 1
            y -= 1
    return ok, n


def _group_kind(industry: Optional[str]) -> str:
    ind = industry or ""
    return "financial" if any(k in ind for k in _FIN_KEYWORDS) else "normal"


def _group_name(gk: str, industry: Optional[str]) -> str:
    """同行分组名：金融统一一组（口径不可比），其余按东财行业细分。"""
    return "金融" if gk == "financial" else (industry or "未分类")


def screen_market(market_key: str, trade_date: date, params: Dict[str, Any],
                  quotes: Dict[Tuple[str, str], Dict[str, Any]],
                  div_years: Dict[Tuple[str, str], Dict[int, float]],
                  ttm: Dict[Tuple[str, str], float],
                  fin: Dict[str, Dict[str, Any]],
                  hk_fetch=None, hk_cached: Optional[Set[str]] = None,
                  special_divs: Optional[Dict[Tuple[str, str], List[str]]] = None
                  ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """单市场筛选。`fin` 为 A 股全量年报；港股传空 dict + `hk_fetch` 回调按需逐只取。"""
    t0 = time.time()
    markets = ("HK",) if market_key.upper() == "HK" else ("SH", "SZ", "BJ")
    universe = D.list_screen_universe(markets)
    stage: Dict[str, Any] = {"universe": len(universe)}

    # 上市年限：不足 N 年不可能满足连续分红，早淘汰省请求（list_date 缺失则保留并标注）
    min_list = trade_date - timedelta(days=365 * params["div_years"])
    intraday = _is_intraday(market_key, trade_date)
    factor = params["intraday_factor"] if intraday else 1.0
    turnover_min = (params["turnover_hk"] if market_key.upper() == "HK"
                    else params["turnover_a"]) * factor
    stage["turnover_min"] = round(turnover_min)
    stage["price_basis"] = "intraday" if intraday else "close"

    window = list(range(trade_date.year - params["div_years"], trade_date.year))
    cands: List[Dict[str, Any]] = []
    dropped = {"no_quote": 0, "st": 0, "young": 0, "illiquid": 0, "penny": 0}
    for row in universe:
        code, mkt = row["code"], row["market"]
        if int(row.get("is_st") or 0):
            dropped["st"] += 1
            continue
        q = quotes.get((mkt, code))
        if not q:
            dropped["no_quote"] += 1
            continue
        ld = row.get("list_date") or q.get("list_date")
        if ld and _parse_date(ld) and _parse_date(ld) > min_list:
            dropped["young"] += 1
            continue
        to = q.get("turnover") or 0
        if to < turnover_min:
            dropped["illiquid"] += 1
            continue
        if q["close"] < 1:
            dropped["penny"] += 1
            continue
        cands.append({
            "code": code, "market": mkt,
            "name": _clean_name(row.get("name") or q.get("name"), mkt),
            "industry": row.get("industry"), "group_kind": _group_kind(row.get("industry")),
            "base_close": q["close"], "prev_close": q.get("prev_close"),
            "price_basis": q.get("price_basis"), "turnover": to, "mcap": q.get("mcap"),
            "list_date": ld,
        })
    stage["dropped_basic"] = dropped
    stage["after_basic"] = len(cands)

    # ---- A：连续分红 + B：股息率 ----
    ttm_since = (trade_date - timedelta(days=365)).isoformat()
    survivors: List[Dict[str, Any]] = []
    div_drop = {"not_continuous": 0, "no_dividend": 0, "low_yield": 0}
    hk_missing = 0
    for it in cands:
        code, mkt = it["code"], it["market"]
        key = (mkt, code)
        ymap = div_years.get(key)
        if market_key.upper() == "HK" and code not in (hk_cached or set()) and not ymap:
            hk_missing += 1
            if not hk_fetch:
                continue
            cache, ymap, ttm_dps = hk_fetch(code)
            if cache:
                D.upsert_dividend_history(cache)
            else:
                D.mark_dividend_scanned([code], "HK", now_iso()[:19].replace("T", " "))
            it["_ttm"] = ttm_dps
        else:
            it["_ttm"] = ttm.get(key, 0.0)
        ymap = ymap or {}
        if not ymap:
            div_drop["no_dividend"] += 1
            continue
        ok, years = _contiguous(ymap, window)
        if not ok:
            div_drop["not_continuous"] += 1
            continue
        it["div_years"] = years
        it["div_year_basis"] = ("assign_period" if market_key.upper() == "HK" else "ex_date")
        # 上一个完整年度的分红总额作为「常态」基准：TTM 明显高于它才可能是特别分红。
        # 用 10 年中位数会把长期提高分红的公司全部误标（中位数只反映十年前的派息水平）。
        prev_years = {y: v for y, v in ymap.items() if 0 < y < trade_date.year and v and v > 0}
        base = prev_years.get(trade_date.year - 1)
        if not base:
            last3 = [prev_years[y] for y in sorted(prev_years)[-3:]]
            base = statistics.median(last3) if last3 else None
        it["_dps_base"] = base
        dps = it["_ttm"]
        it["dps_ttm"] = round(dps, 6) if dps else None
        yld = (dps / it["base_close"] * 100) if dps and it["base_close"] else None
        it["yield_pct"] = round(yld, 3) if yld is not None else None
        if yld is None or yld <= params["yield_min"]:
            div_drop["low_yield"] += 1
            continue
        survivors.append(it)
    stage["dropped_dividend"] = div_drop
    stage["hk_cache_missing"] = hk_missing
    stage["after_dividend"] = len(survivors)

    # ---- 财务：A 股已批量取好；港股只对活下来的候选逐只取 ----
    fin_drop = 0
    for it in survivors:
        f = fin.get(it["code"])
        if f is None and market_key.upper() == "HK":
            try:
                f = fetch_hk_financials(it["code"])
            except Exception as e:      # noqa: BLE001  单只失败不拖垮整轮
                log.warning("港股财务失败 %s: %s", it["code"], e)
                f = {}
            time.sleep(_PAGE_SLEEP)
        if not f:
            fin_drop += 1
            it["_no_fin"] = True
            continue
        it.update({"gross_margin_pct": f.get("gross_margin"),
                   "net_margin_pct": f.get("net_margin"),
                   "roe_pct": f.get("roe"),
                   "fin_basis": f"{f.get('report_date')}({f.get('basis')})"})
        # 港股行业名有时不含「银行/保险」，用报表的 ORG_TYPE 兜一层金融分组识别
        org = str(f.get("org_type") or "")
        if org and any(k in org for k in _FIN_KEYWORDS) and it["group_kind"] != "financial":
            it["group_kind"] = "financial"
            it["_org_type"] = org
    if market_key.upper() == "HK":
        stage["hk_no_financials"] = fin_drop
    else:
        stage["no_financials"] = fin_drop

    # ---- 同行分位：A 股样本取全行业所有有年报的股票，港股只能取本轮候选（无批量接口）----
    peer_pool = survivors if market_key.upper() == "HK" else _peer_pool_all(universe, fin)
    groups: Dict[Tuple[str, str], Dict[str, List[float]]] = {}
    for p in peer_pool:
        gk = p.get("group_kind") or _group_kind(p.get("industry"))
        gname = _group_name(gk, p.get("industry"))
        bucket = groups.setdefault((gk, gname), {"gm": [], "nm": []})
        mv = p.get("roe_pct") if gk == "financial" else p.get("gross_margin_pct")
        if mv is not None:
            bucket["gm"].append(float(mv))
        if p.get("net_margin_pct") is not None:
            bucket["nm"].append(float(p["net_margin_pct"]))
    for b in groups.values():
        b["gm"].sort(); b["nm"].sort()

    # ---- C：同行领先 + 打分排序 ----
    final: List[Dict[str, Any]] = []
    c_drop = {"no_fin": 0, "below_peer": 0, "small_group_median": 0, "degraded_floor": 0}
    for it in survivors:
        if it.get("_no_fin"):
            c_drop["no_fin"] += 1
            continue
        gk = it["group_kind"]
        gname = _group_name(gk, it["industry"])
        bucket = groups.get((gk, gname)) or {"gm": [], "nm": []}
        small = len(bucket["nm"]) < params["peer_min"]
        gm_val = it.get("roe_pct") if gk == "financial" else it.get("gross_margin_pct")
        gm_rank = _pct_rank(bucket["gm"], gm_val)
        nm_rank = _pct_rank(bucket["nm"], it.get("net_margin_pct"))
        if gm_rank is None or nm_rank is None:
            c_drop["no_fin"] += 1
            continue
        gate = 50.0 if small else params["peer_pct"]
        if gm_rank < gate or nm_rank < gate:
            c_drop["below_peer"] += 1
            continue
        if small:
            roe = it.get("roe_pct")
            nm = it.get("net_margin_pct")
            if roe is None or nm is None or roe < _FLOOR_ROE or nm < _FLOOR_NM:
                c_drop["degraded_floor"] += 1
                continue
            c_drop["small_group_median"] += 1
        it["gm_rank_pct"] = gm_rank
        it["nm_rank_pct"] = nm_rank
        reasons = _special_div_reasons(it, special_divs)
        it["special_div"] = "；".join(reasons)
        it["note"] = _note_of(it, small, gname)
        final.append(it)
    stage["dropped_peer"] = c_drop
    stage["passed"] = len(final)

    # 综合分：股息率与连续年数取本期入选集内分位，行业分位沿用组内口径
    ylds = sorted(float(x["yield_pct"]) for x in final)
    yrs = sorted(float(x["div_years"]) for x in final)
    w = params["weights"]
    for it in final:
        yr = _pct_rank(ylds, float(it["yield_pct"])) or 0
        yn = _pct_rank(yrs, float(it["div_years"])) or 0
        it["score"] = round(w[0] * yr + w[1] * yn
                            + w[2] * (it["gm_rank_pct"] or 0)
                            + w[3] * (it["nm_rank_pct"] or 0), 3)
    for gk in ("normal", "financial"):
        sub = sorted([x for x in final if x["group_kind"] == gk],
                     key=lambda x: x["score"], reverse=True)
        for i, it in enumerate(sub, 1):
            it["rank_no"] = i
    stage["secs"] = round(time.time() - t0, 1)
    return final, stage


def _peer_pool_all(universe: List[dict], fin: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A 股同行分位样本 = 全行业所有有年报数据的股票（不只是候选），口径更公允。"""
    out = []
    for row in universe:
        f = fin.get(row["code"])
        if not f:
            continue
        out.append({
            "code": row["code"], "industry": row.get("industry"),
            "group_kind": _group_kind(row.get("industry")),
            "gross_margin_pct": f.get("gross_margin"),
            "net_margin_pct": f.get("net_margin"),
            "roe_pct": f.get("roe"),
        })
    return out


def _special_div_reasons(it: Dict[str, Any], special_divs: Optional[Dict[Tuple[str, str], List[str]]]) -> List[str]:
    """TTM 股息率可能被一次性特别分红抬高：方案文本明示「特别」或明显高于上一完整年度。"""
    reasons: List[str] = []
    texts = (special_divs or {}).get((it["market"], it["code"])) or []
    if texts:
        reasons.append(f"分红方案明示特别股息（{texts[0][:40]}）")
    dps, base = it.get("dps_ttm"), it.get("_dps_base")
    if dps and base and base > 0 and dps / base > _SPECIAL_RATIO:
        reasons.append(f"TTM 每股分红 {dps:.3f} 是上一完整年度 {base:.3f} 的 "
                       f"{dps / base:.1f} 倍，疑似含特别分红")
    return reasons


def _note_of(it: Dict[str, Any], small_group: bool, gname: str) -> str:
    bits = []
    if it["group_kind"] == "financial":
        bits.append("金融分组：以加权ROE替代毛利率判定")
    if it.get("_org_type"):
        bits.append(f"按报表机构类型「{it['_org_type']}」归入金融分组")
    if small_group:
        bits.append(f"同行样本<{gname}>不足，降级为中位数门槛"
                    f"（已按 ROE≥{_FLOOR_ROE:.0f}%、净利率≥{_FLOOR_NM:.0f}% 复核）")
    if it.get("special_div"):
        bits.append(f"股息率需复核：{it['special_div']}")
    if it.get("price_basis") == "prev_close":
        bits.append("定价用昨收（当日无报价）")
    if it.get("fin_basis", "").endswith("(interim)"):
        bits.append(f"财务口径为中期报告 {it.get('fin_basis')}")
    return "；".join(bits)


def _is_intraday(market_key: str, trade_date: date) -> bool:
    """只有「跑的就是今天且还没收盘」才算盘中。

    跨零点补跑昨日（或 --date 回补）时行情已是全日数据，若仍按盘中缩放
    成交额门槛会放进一批流动性不足的票。
    """
    now = C.now_bj()
    if trade_date != now.date():
        return False
    close_hour = 16 if market_key.upper() == "HK" else 15
    return now.hour < close_hour


def _parse_date(s: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10])
    except (ValueError, TypeError):
        return None


# ============================================================
# 6. 编排：一轮筛选 / 港股分红回填
# ============================================================

def run_screen(markets: Sequence[str] = ("A", "HK"), trade_date: Optional[date] = None,
               params: Optional[Dict[str, Any]] = None, persist: bool = True,
               hk_fetch_limit: int = 400) -> Dict[str, Any]:
    """跑一轮筛选。返回 {run_id, trade_date, stage, items, counts}。

    `persist=False` 时只算不写库（本地无 MySQL 时用于验证逻辑与数据源）。
    """
    params = params or params_from_config()
    trade_date = trade_date or C.now_bj().date()
    run_id = f"vs_{trade_date.strftime('%Y%m%d')}"
    window_start = trade_date.year - params["div_years"] - 1
    # 硬门槛只看 window_start 起的 N 年；但「连续年数」要能回推得更久（中银香港 24 年、
    # 长江电力 20+ 年），否则所有入选股都被压成同一个数，打分与展示都失真。
    map_start = max(1990, window_start - 25)
    ttm_since = (trade_date - timedelta(days=365)).isoformat()
    result: Dict[str, Any] = {"run_id": run_id, "trade_date": trade_date.isoformat(),
                              "stage": {}, "items": {}, "counts": {}, "params": params}
    if persist:
        D.save_value_screen_run({"run_id": run_id, "trade_date": trade_date.isoformat(),
                                 "markets": ",".join(m.upper() for m in markets),
                                 "params": params, "status": "running"})
    for mk in markets:
        mk = mk.upper()
        if mk not in ("A", "HK"):
            continue
        t0 = time.time()
        stage: Dict[str, Any] = {}
        items: List[Dict[str, Any]] = []
        try:
            quotes = fetch_quotes(mk)
            stage["quotes"] = len(quotes)
            if not quotes:
                stage["error"] = "批量行情未返回（clist 不可达）"
                raise RuntimeError(stage["error"])

            hk_fetch = None
            hk_cached: Set[str] = set()
            if mk == "HK":
                hk_cached = D.dividend_cached_codes("HK", window_start) if persist else set()
                stage["hk_cached"] = len(hk_cached)
                budget = {"n": 0}

                def hk_fetch(code: str, _b=budget) -> Tuple[List[dict], Dict[int, float], float]:
                    """逐只补拉；预算用尽后返回空（该股本轮不入榜，记入 stage 供复盘）。"""
                    _b["n"] += 1
                    if _b["n"] > hk_fetch_limit:
                        return [], {}, 0.0
                    time.sleep(_PAGE_SLEEP)
                    return fetch_hk_dividends(code, ttm_since)

                div_years_map: Dict[Tuple[str, str], Dict[int, float]] = (
                    D.dividend_year_map(("HK",), map_start) if persist else {})
                special_divs = (D.dividend_special_flags(("HK",), ttm_since)
                                if persist else {})
                ttm_map: Dict[Tuple[str, str], float] = (
                    D.dividend_ttm_map(("HK",), ttm_since) if persist else {})
                fin_map: Dict[str, Dict[str, Any]] = {}
            else:
                cache_rows, fetched_years, ttm_map = fetch_a_dividends(window_start, ttm_since)
                stage["a_dividend_rows"] = len(cache_rows)
                if persist and cache_rows:
                    D.upsert_dividend_history(cache_rows)
                # 本轮只抓 window_start 起的分红；更早年份从缓存读（一次性回补写入），
                # 否则连续年数会被窗口截断成同一个值。
                div_years_map = D.dividend_year_map(_A_MARKETS, map_start) if persist else {}
                for k, ym in fetched_years.items():
                    merged = dict(div_years_map.get(k) or {})
                    merged.update(ym)
                    div_years_map[k] = merged
                special_divs = (D.dividend_special_flags(_A_MARKETS, ttm_since)
                                if persist else {})
                rd = latest_a_report_date(trade_date)
                stage["a_report_date"] = rd
                fin_map = fetch_a_financials(rd) if rd else {}
                stage["a_financials"] = len(fin_map)
                if not fin_map:
                    stage["error"] = "A 股年报批量接口未返回数据"
                    raise RuntimeError(stage["error"])

            items, s2 = screen_market(mk, trade_date, params, quotes, div_years_map,
                                      ttm_map, fin_map, hk_fetch=hk_fetch,
                                      hk_cached=hk_cached, special_divs=special_divs)
            if hk_fetch:
                stage["hk_fetch_budget"] = hk_fetch_limit
            stage.update(s2)
            if persist:
                D.replace_value_screen_items(run_id, trade_date.isoformat(), mk, items)
        except Exception as e:      # noqa: BLE001  单市场失败不影响另一市场
            stage["error"] = f"{type(e).__name__}: {e}"
            log.exception("筛选失败 market=%s", mk)
        stage["total_secs"] = round(time.time() - t0, 1)
        result["stage"][mk] = stage
        result["items"][mk] = items
        result["counts"][mk] = len(items)
    result["status"] = ("succeeded"
                        if all("error" not in s for s in result["stage"].values())
                        else "failed")
    if persist:
        err = "; ".join(f"{k}:{v['error']}" for k, v in result["stage"].items() if "error" in v)
        D.finish_value_screen_run(run_id, result["status"], result["stage"], err)
    return result


def backfill_hk_dividends(codes: Optional[Sequence[str]] = None,
                          start_year: Optional[int] = None,
                          limit: Optional[int] = None,
                          resume: bool = True) -> Dict[str, Any]:
    """港股分红冷启动回填（可断点续跑：已缓存的代码跳过）。"""
    today = C.now_bj().date()
    start_year = start_year or (today.year - 12)
    ttm_since = (today - timedelta(days=365)).isoformat()
    if not codes:
        codes = [r["code"] for r in D.list_screen_universe(("HK",))]
    cached = D.dividend_cached_codes("HK", start_year) if resume else set()
    todo = [c for c in codes if c not in cached]
    if limit:
        todo = todo[:limit]
    stats = {"total": len(codes), "cached": len(cached), "todo": len(todo),
             "done": 0, "with_dividend": 0, "errors": 0, "started_at": now_iso()}
    t0 = time.time()
    for i, code in enumerate(todo, 1):
        try:
            cache, _years, _ttm = fetch_hk_dividends(code, ttm_since)
            if cache:
                D.upsert_dividend_history(cache)
                stats["with_dividend"] += 1
            else:
                D.mark_dividend_scanned([code], "HK", now_iso()[:19].replace("T", " "))
            stats["done"] += 1
        except Exception as e:      # noqa: BLE001
            stats["errors"] += 1
            log.warning("港股分红回填失败 %s: %s", code, e)
        time.sleep(_PAGE_SLEEP)
        if i % 200 == 0:
            log.info("港股分红回填进度 %s/%s（有分红 %s，失败 %s，%.0fs）",
                     i, len(todo), stats["with_dividend"], stats["errors"], time.time() - t0)
    stats["secs"] = round(time.time() - t0, 1)
    return stats


def backfill_a_dividends(start_year: int = 1990) -> Dict[str, Any]:
    """A 股分红一次性宽窗回填：把 start_year 起的除权除息明细写进缓存。

    每日筛选只抓近 11 年（够判定门槛），连续年数则从缓存回推更久；不先回填一次，
    所有入选股的「连续分红年数」都会停在窗口长度上。
    """
    t0 = time.time()
    rows, _years, _ttm = fetch_a_dividends(start_year, "9999-01-01")
    written = 0
    for i in range(0, len(rows), 5000):        # 分批写，避免单条 SQL 超过 max_allowed_packet
        written += D.upsert_dividend_history(rows[i:i + 5000])
    stats = {"start_year": start_year, "rows": len(rows), "written": written,
             "codes": len({(r["market"], r["code"]) for r in rows}),
             "secs": round(time.time() - t0, 1)}
    log.info("A 股分红宽窗回填完成 %s", stats)
    return stats
