"""价值投资分析服务：东财 F10 数据底稿 + 凡人资本分析技能 + LLM 报告

- 技能：仓库内 `skills/凡人资本分析`（Qoder Skill 原样内置，提示词取自 SKILL.md 与 references）
- A 股：近 10 年年报（利润表/资产负债表/现金流量表）+ 主要指标 + 分红 + 主营构成，
  全部来自东财 F10；港股/美股 F10 接口不可直连（实测 30x 跳转），仅行情/K线，缺口如实标注
- 红线：缺失字段一律 N/A，不估算、不填充；LLM 只允许基于底稿数字写结论
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import config as C
import llm
from services.providers.base import http, now_iso, to_float
from services.providers.eastmoney import (
    _US_KLINE_HOSTS,
    em_secid,
    fetch_stock_detail,
    fetch_us_kline_ex,
)

log = logging.getLogger("value_analysis")

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "凡人资本分析"

_F10 = "https://emweb.securities.eastmoney.com/PC_HSF10"
_HEADERS = {"User-Agent": C.USER_AGENT, "Referer": "https://emweb.securities.eastmoney.com/"}
_CACHE_TTL = 6 * 3600
_cache: Dict[str, Any] = {}
_cache_lock = threading.Lock()

MARKETS = {"a": "A股", "hk": "港股", "us": "美股"}

_DIV_RE = re.compile(r"10\s*派\s*([\d.]+)\s*元")
_OP_TYPE = {"1": "按行业", "2": "按产品", "3": "按地区", "4": "按销售模式"}


def _cached(key: str, producer):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    val = producer()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def _get_json(url: str) -> Optional[dict]:
    data = http.get(url, headers=_HEADERS, timeout=15, retries=2)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None
    return data if isinstance(data, dict) else None


def _f10_symbol(code: str) -> str:
    """A 股 F10 代码：SH/SZ/BJ + 数字（东财 F10 用前缀式）"""
    c = code.strip().upper()
    if c[:2] in ("SH", "SZ", "BJ"):
        return c
    if c[:1] in ("6", "9"):
        return "SH" + c
    if c[:1] in ("0", "2", "3"):
        return "SZ" + c
    if c[:1] in ("4", "8"):
        return "BJ" + c
    return "SH" + c


# ============================================================
# 1. 东财 F10 抓取（A 股）
# ============================================================

def _fetch_indicator(symbol: str) -> Dict[int, dict]:
    data = _get_json(f"{_F10}/NewFinanceAnalysis/ZYZBAjaxNew?type=1&code={symbol}")
    out: Dict[int, dict] = {}
    for r in (data or {}).get("data") or []:
        try:
            out[int(str(r.get("REPORT_DATE"))[:4])] = r
        except (ValueError, TypeError):
            continue
    return out


def _fetch_statement(endpoint: str, symbol: str, years: List[int]) -> Dict[int, dict]:
    """三大报表按年度取：接口单次最多返回 5 个报告期，按 5 年一批请求。

    companyType 4=通用；银行/保险/证券的报表模板不同，通用模板取不到时依次回退。
    """
    out: Dict[int, dict] = {}
    dates = [f"{y}-12-31" for y in years]
    for i in range(0, len(dates), 5):
        chunk = dates[i:i + 5]
        for ctype in (4, 1, 2, 3):
            url = (f"{_F10}/NewFinanceAnalysis/{endpoint}?companyType={ctype}"
                   f"&reportDateType=0&reportType=1&dates={','.join(chunk)}&code={symbol}")
            data = _get_json(url)
            rows = (data or {}).get("data") or []
            if not rows:
                continue
            for r in rows:
                try:
                    out[int(str(r.get("REPORT_DATE"))[:4])] = r
                except (ValueError, TypeError):
                    continue
            break
    return out


def _fetch_dividends(symbol: str) -> Dict[int, float]:
    """分红方案 → {除权年份: 每股现金分红(元)}；只取「10派X元」，送转不折算。"""
    data = _get_json(f"{_F10}/BonusFinancing/PageAjax?code={symbol}")
    per_year: Dict[int, float] = {}
    for r in (data or {}).get("fhyx") or []:
        m = _DIV_RE.search(r.get("IMPL_PLAN_PROFILE") or "")
        if not m:
            continue
        dps = to_float(m.group(1))
        raw = str(r.get("EX_DIVIDEND_DATE") or r.get("NOTICE_DATE") or "")
        try:
            y = int(raw[:4])
        except ValueError:
            continue
        if dps and y:
            per_year[y] = round(per_year.get(y, 0.0) + dps / 10, 4)
    return per_year


def _fetch_business(symbol: str) -> Dict[str, Any]:
    data = _get_json(f"{_F10}/BusinessAnalysis/PageAjax?code={symbol}")
    rows = (data or {}).get("zygcfx") or []
    if not rows:
        return {}
    latest = max((str(r.get("REPORT_DATE") or "")[:10] for r in rows), default="")
    groups: Dict[str, List[dict]] = {}
    for r in rows:
        if str(r.get("REPORT_DATE") or "")[:10] != latest:
            continue
        label = _OP_TYPE.get(str(r.get("MAINOP_TYPE")), str(r.get("MAINOP_TYPE")))
        groups.setdefault(label, []).append({
            "name": r.get("ITEM_NAME"),
            "income": to_float(r.get("MAIN_BUSINESS_INCOME")),
            "income_ratio": to_float(r.get("MBI_RATIO")),
            "gross_margin": to_float(r.get("GROSS_RPOFIT_RATIO")),
        })
    return {
        "report_date": latest,
        "groups": [
            {"type": t, "items": sorted(v, key=lambda x: x.get("income") or 0, reverse=True)[:8]}
            for t, v in groups.items()
        ],
    }


# ============================================================
# 2. 行情 / K 线
# ============================================================

def _fetch_kline_em(market: str, code: str, lmt: int) -> List[dict]:
    rows: List[dict] = []
    if market == "us":
        rows = fetch_us_kline_ex(code, days=lmt, fq="hfq").get("rows") or []
    else:
        secid = em_secid(market, code)
        # fqt=2 后复权：前复权在长周期大额分红后会出现负价（茅台 2016 年即已为负），
        # 位置分位与回撤会被污染；后复权是恒正的累计口径，适合十年统计
        q = (f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
             f"&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=2&beg=0&end=20500101&lmt={lmt}")
        for host in _US_KLINE_HOSTS:
            data = _get_json(f"{host}/api/qt/stock/kline/get{q}")
            klines = ((data or {}).get("data") or {}).get("klines") or []
            if not klines:
                continue
            for line in klines:
                p = str(line).split(",")
                if len(p) < 6:
                    continue
                try:
                    rows.append({"date": p[0], "open": float(p[1]), "close": float(p[2]),
                                 "high": float(p[3]), "low": float(p[4]),
                                 "volume": float(p[5])})
                except (ValueError, TypeError):
                    continue
            if rows:
                break
    # 数据源顺序不一致：东财 kline 为 日期,开,收,高,低,量（与美股解析同源）
    rows = [r for r in rows if r.get("close")]
    # 前复权在久远历史（大额分红累积）可能出现负价，只保留最近约 10 年（2500 交易日）
    return rows[-min(lmt, 2500):] if rows else []


_TX_KLINE = "https://web.ifzq.gtimg.cn/appstock/app"


def _tx_symbol(market: str, code: str) -> str:
    c = code.strip().upper()
    if market == "hk":
        return "hk" + c.zfill(5)
    if market == "us":
        text = http.get(f"https://qt.gtimg.cn/q=us{c}", headers=_HEADERS, timeout=10)
        m = re.search(r'"([^"]+)"', text if isinstance(text, str) else "")
        if m:
            parts = m.group(1).split("~")
            if len(parts) > 2 and parts[2]:
                return "us" + parts[2]
        return "us" + c
    c = c[-6:]
    if c[:1] in ("6", "9"):
        return "sh" + c
    if c[:1] in ("4", "8"):
        return "bj" + c
    return "sz" + c


def _fetch_kline_tx(market: str, code: str) -> List[dict]:
    """腾讯月线兜底：东财 push2his 在部分机房被 IP 级拦截（RemoteDisconnected）。

    返回最近 ~200 个月；A 股取 hfq 后复权，港股腾讯无后复权（month 不复权），
    美股 usfqkline 取 qfq。
    """
    sym = _tx_symbol(market, code)
    fq = "hfq" if market == "a" else "qfq"
    path = "usfqkline/get" if market == "us" else "fqkline/get"
    data = _get_json(f"{_TX_KLINE}/{path}?param={sym},month,,,200,{fq}")
    node = ((data or {}).get("data") or {}).get(sym) or {}
    series = node.get(f"{fq}month") or node.get("month") or node.get("qfqmonth") or []
    rows = []
    for item in series:
        if not isinstance(item, list) or len(item) < 6:
            continue
        try:
            rows.append({"date": str(item[0])[:10], "open": float(item[1]),
                         "close": float(item[2]), "high": float(item[3]),
                         "low": float(item[4]), "volume": float(item[5])})
        except (ValueError, TypeError):
            continue
    rows = [r for r in rows if r.get("close")]
    return rows[-130:]


def _fetch_kline(market: str, code: str, lmt: int = 2500) -> Dict[str, Any]:
    rows = _fetch_kline_em(market, code, lmt)
    if rows:
        return {"rows": rows, "fq": "hfq", "source": "eastmoney"}
    log.warning("东财 K 线不可用，改用腾讯月线兜底：%s/%s", market, code)
    fq = "hfq" if market == "a" else ("qfq" if market == "us" else "none")
    return {"rows": _fetch_kline_tx(market, code), "fq": fq, "source": "tencent"}


def _kline_stats(rows: List[dict], fq: str = "hfq") -> Dict[str, Any]:
    if not rows:
        return {}
    closes = [r["close"] for r in rows]
    latest = rows[-1]
    hi_i = max(range(len(closes)), key=closes.__getitem__)
    lo_i = min(range(len(closes)), key=closes.__getitem__)
    hi, lo, last = closes[hi_i], closes[lo_i], closes[-1]
    span_days = (date.fromisoformat(latest["date"][:10])
                 - date.fromisoformat(rows[0]["date"][:10])).days
    span_years = max(0.5, span_days / 365.25)
    # 前复权口径下的累计涨幅年化（分红不再单列，仅作位置参考）；
    # 极端复权下首尾价格可能非正，此时不给年化而不是给复数
    base = closes[0]
    cagr = ((last / base) ** (1 / span_years) - 1) * 100 if base and base > 0 and last > 0 else None
    peak, max_dd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        if peak:
            max_dd = min(max_dd, c / peak - 1)
    rets = [(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes)) if closes[i - 1]]
    vol = None
    # 日线按 250 交易日年化；腾讯兜底为月线，按 12 期年化
    periods = 12 if len(rows) > 1 and span_days / (len(rows) - 1) > 20 else 250
    if len(rets) > 30:
        mean = sum(rets) / len(rets)
        var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
        vol = (var ** 0.5) * (periods ** 0.5) * 100
    monthly: List[Dict[str, Any]] = []
    for r in rows:
        ym = r["date"][:7]
        if monthly and monthly[-1]["month"] == ym:
            monthly[-1]["close"] = r["close"]
        else:
            monthly.append({"month": ym, "close": r["close"]})
    return {
        "fq": fq,
        "start_date": rows[0]["date"][:10], "latest_date": latest["date"][:10],
        "latest_close": last,
        "high": hi, "high_date": rows[hi_i]["date"][:10],
        "low": lo, "low_date": rows[lo_i]["date"][:10],
        "position_pct": round((last - lo) / (hi - lo) * 100, 1) if hi > lo else None,
        "cagr_pct": round(cagr, 1) if cagr is not None else None,
        "max_drawdown_pct": round(max_dd * 100, 1),
        "annual_vol_pct": round(vol, 1) if vol is not None else None,
        "monthly_closes": monthly[-130:],
    }


# ============================================================
# 3. 底稿组装
# ============================================================

def _num(r: Optional[dict], key: str):
    return to_float((r or {}).get(key))


def _build_a_share(code: str, data: Dict[str, Any]) -> None:
    symbol = _f10_symbol(code)
    ind = _fetch_indicator(symbol)
    # 主要指标接口只给 9 个年度，补足到最近 10 个年报年份（报表接口按日期取）
    guessed = {date.today().year - 1 - i for i in range(10)}
    years = sorted(set(ind.keys()) | guessed, reverse=True)[:10]
    lrb = _fetch_statement("lrbAjaxNew", symbol, years)
    zcfzb = _fetch_statement("zcfzbAjaxNew", symbol, years)
    xjllb = _fetch_statement("xjllbAjaxNew", symbol, years)
    div = _fetch_dividends(symbol)
    biz = _fetch_business(symbol)

    if not (lrb or zcfzb or xjllb):
        data["gaps"].append("A股三大报表接口均未返回数据（可能是新股/退市/接口异常），财务表全部标 N/A")
    name = None
    for src in (lrb, zcfzb, xjllb, ind):
        first = next(iter(src.values()), None) if src else None
        if first and first.get("SECURITY_NAME_ABBR"):
            name = first["SECURITY_NAME_ABBR"]
            break
    if name and not data["stock"].get("name"):
        data["stock"]["name"] = name

    price = data["stock"].get("price")
    t1, t2, t2b = [], [], []
    prev_assets = None
    for y in years:
        l, z, x, k = lrb.get(y), zcfzb.get(y), xjllb.get(y), ind.get(y)
        revenue = _num(l, "TOTAL_OPERATE_INCOME")
        cost = _num(l, "OPERATE_COST")
        profit = _num(l, "PARENT_NETPROFIT")
        gross = (revenue - cost) / revenue * 100 if revenue and cost is not None else _num(k, "XSMLL")
        net_margin = profit / revenue * 100 if revenue and profit is not None else _num(k, "XSJLL")
        roe = _num(k, "ROEJQ")
        if roe is None and profit is not None:
            eq = _num(z, "TOTAL_PARENT_EQUITY") or _num(z, "TOTAL_EQUITY")
            roe = profit / eq * 100 if eq else None
        t1.append({
            "year": y, "revenue": revenue, "revenue_yoy": _num(k, "TOTALOPERATEREVETZ"),
            "net_profit": profit, "profit_yoy": _num(k, "PARENTNETPROFITTZ"),
            "gross_margin_pct": round(gross, 2) if gross is not None else None,
            "net_margin_pct": round(net_margin, 2) if net_margin is not None else None,
            "roe_pct": roe,
        })

        ocf = _num(x, "NETCASH_OPERATE")
        capex = _num(x, "CONSTRUCT_LONG_ASSET")
        fcf = (ocf - capex) if ocf is not None and capex is not None else _num(x, "FCFF_BACK")
        dps = div.get(y)
        t2.append({
            "year": y, "ocf": ocf, "net_profit": profit,
            "ocf_to_profit": round(ocf / profit, 2) if ocf is not None and profit else None,
            "dps": dps,
            "dividend_yield_pct": round(dps / price * 100, 2) if dps and price else None,
        })

        assets = _num(z, "TOTAL_ASSETS")
        liab = _num(z, "TOTAL_LIABILITIES")
        debt_ratio = (liab / assets * 100) if assets and liab is not None else _num(k, "ZCFZL")
        roa = None
        if profit is not None and assets:
            base_assets = (assets + prev_assets) / 2 if prev_assets else assets
            roa = profit / base_assets * 100 if base_assets else None
        prev_assets = assets
        t2b.append({
            "year": y, "ocf": ocf, "icf": _num(x, "NETCASH_INVEST"),
            "fcf": _num(x, "NETCASH_FINANCE"), "free_cash_flow": fcf,
            "capex": capex, "end_cash": _num(x, "END_CASH"),
            "total_assets": assets, "total_liabilities": liab,
            "debt_ratio_pct": round(debt_ratio, 2) if debt_ratio is not None else None,
            "roa_pct": round(roa, 2) if roa is not None else None,
            "roe_pct": roe,
        })

    def _cagr(vals):
        seq = [v for v in vals if v is not None]
        if len(seq) < 2 or seq[-1] <= 0 or seq[0] <= 0:
            return None
        n = len(seq) - 1
        return round(((seq[0] / seq[-1]) ** (1 / n) - 1) * 100, 2)

    fin_summary = {
        "revenue_cagr_10y_pct": _cagr([x["revenue"] for x in t1]),
        "profit_cagr_10y_pct": _cagr([x["net_profit"] for x in t1]),
        "cum_net_profit": round(sum(x["net_profit"] for x in t1 if x["net_profit"]), 2),
        "cum_ocf": round(sum(x["ocf"] for x in t2 if x["ocf"]), 2),
        "cum_dividend_per_share": round(sum(v for v in div.values() if v), 4) if div else None,
    }
    if not div:
        data["gaps"].append("分红数据未返回，T2 股息列 N/A")
    if not biz:
        data["gaps"].append("主营构成未返回，T3 标 N/A")
    data["t1_growth"] = t1
    data["t2_cash_dividend"] = t2
    data["t2b_balance"] = t2b
    data["t3_business"] = biz
    data["finance_summary"] = fin_summary


def build_dataset(market: str, code: str) -> Dict[str, Any]:
    market = (market or "").lower()
    quote = fetch_stock_detail(market, code) or {}

    def _q(v):
        # 行情接口对缺失字段回 0（部分港股 PE），0 不是有效值，如实转 None
        return None if v in (None, 0, 0.0) else v

    data: Dict[str, Any] = {
        "generated_at": now_iso(),
        "market": market,
        "market_label": MARKETS.get(market, market),
        "stock": {
            "code": code.upper(), "name": quote.get("name"),
            "price": _q(quote.get("price")), "pe": _q(quote.get("pe")),
            "pb": _q(quote.get("pb")), "mcap_total": _q(quote.get("mcap_total")),
            "mcap_float": _q(quote.get("mcap_float")),
        },
        "gaps": [],
        "t1_growth": [], "t2_cash_dividend": [], "t2b_balance": [],
        "t3_business": {}, "finance_summary": {},
        "kline_stats": {},
    }
    if market == "a":
        _build_a_share(code, data)
    else:
        data["gaps"].append(
            f"{MARKETS.get(market, market)} F10 财务报表接口不可直连，"
            "T1/T2/T2-B/T3 财务数据缺口如实标注；仅提供行情与 K 线位置"
        )
    kl = _fetch_kline(market, code)
    stats = _kline_stats(kl["rows"], kl["fq"])
    data["kline_stats"] = stats
    if not stats:
        data["gaps"].append("K 线数据未返回，技术面位置无法计算")
    elif kl["source"] == "tencent":
        data["gaps"].append(
            "东财 K 线接口在本机不可达，技术面改取腾讯月线兜底"
            + ("（港股不复权，未含分红再投，涨幅/回撤略偏保守）" if market == "hk" else "")
        )
    if not data["stock"].get("name"):
        data["stock"]["name"] = code.upper()
    return data


# ============================================================
# 4. 技能提示词 + LLM 报告
# ============================================================

_REF_ORDER = [
    "SKILL.md",
    "references/financial-tables.md",
    "references/masters-framework.md",
    "references/three-layer-core.md",
    "references/glossary.md",
]
_CHAR_BUDGET = 60000
_prompt_cache: Dict[str, Any] = {}


def skill_prompt() -> str:
    """按优先级拼装技能正文，超长时截断尾部（保留 SKILL.md 与表格规范）。"""
    try:
        mtimes = tuple((p, (SKILL_DIR / p).stat().st_mtime) for p in _REF_ORDER
                       if (SKILL_DIR / p).exists())
    except OSError:
        mtimes = ()
    if _prompt_cache.get("mtimes") == mtimes and _prompt_cache.get("text"):
        return _prompt_cache["text"]
    parts: List[str] = []
    used = 0
    for rel in _REF_ORDER:
        p = SKILL_DIR / rel
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8")
        if used + len(txt) > _CHAR_BUDGET:
            txt = txt[:max(0, _CHAR_BUDGET - used)]
            parts.append(f"\n<!-- {rel}（因长度截断） -->\n" + txt)
            break
        parts.append(txt)
        used += len(txt)
    text = "\n\n".join(parts)
    _prompt_cache.update({"mtimes": mtimes, "text": text})
    return text


_OUTPUT_RULES = """\
【输出要求】
1. 输出一份完整 Markdown 报告，结构严格按技能：四层框架（基本面/估值/技术面/大师视角）+ 六张数据表（T1 十年成长与盈利、T2 十年现金流与股东回报、T2-B 十年资产负债与现金流结构、T3 主要增长业务、T4 未来经营利润预测与情景、T5 市场变化与同行竞争）+ 点睛 + 风险与信号 + 数据来源。
2. 只能使用【数据底稿】中给出的数字与事实。底稿没有的数字一律写 N/A，禁止编造、禁止用“约”“大概”补数。
3. T4/T5 可以做条件化推演，但必须标注「假设 / 待验证」，并说明依据的是底稿中的哪项数据；同行对比数据未提供时明确写“同行数据缺口”。
4. 专业技能缩写首次出现时用「中文全称（缩写）」格式；不输出 HTML，不输出 PDF。
5. 开头先给 5 行以内的核心结论摘要。
"""


def _llm_report(data: Dict[str, Any]) -> Optional[str]:
    if not llm.llm_enabled():
        return None
    stock = data.get("stock") or {}
    payload = {k: data.get(k) for k in (
        "market_label", "stock", "finance_summary", "t1_growth",
        "t2_cash_dividend", "t2b_balance", "t3_business", "kline_stats", "gaps",
    )}
    payload["kline_stats"] = {k: v for k, v in (data.get("kline_stats") or {}).items()
                              if k != "monthly_closes"}
    user = (
        f"请按「凡人资本分析」技能，对 {stock.get('name') or ''}（{stock.get('code')}，"
        f"{data.get('market_label')}）做价值投资分析。\n\n"
        f"=== 数据底稿（数据截止 {data.get('generated_at')}，缺失即 N/A） ===\n"
        f"{json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
        f"=== 已知数据缺口 ===\n" + ("\n".join(f"- {g}" for g in data.get("gaps") or []) or "无") +
        "\n\n" + _OUTPUT_RULES
    )
    messages = [
        {"role": "system", "content": "你是「凡人资本分析」技能的执行器，严格按以下技能正文执行：\n\n" + skill_prompt()},
        {"role": "user", "content": user},
    ]
    content = llm.chat_markdown(messages, max_tokens=6000, temperature=0.3, timeout=140)
    if content:
        llm.mark_used("value_analysis")
    return content


# ============================================================
# 5. 降级底稿（LLM 未配置/失败时仍给六张表）
# ============================================================

def _fmt(v, digits: int = 2) -> str:
    if v is None:
        return "N/A"
    if isinstance(v, (int, float)):
        if abs(v) >= 1e8:
            return f"{v / 1e8:,.2f} 亿"
        if isinstance(v, float):
            return f"{v:,.{digits}f}"
        return f"{v:,}"
    return str(v)


def _fallback_markdown(data: Dict[str, Any]) -> str:
    s = data.get("stock") or {}
    lines = [
        f"# {s.get('name')}（{s.get('code')}）价值投资分析 · 数据底稿",
        "",
        f"> 数据截止：{data.get('generated_at')}　市场：{data.get('market_label')}　"
        f"现价：{_fmt(s.get('price'))}　PE：{_fmt(s.get('pe'))}　PB：{_fmt(s.get('pb'))}",
        "> LLM 未启用或调用失败，以下为确定性数据底稿（不含推演性结论）。",
        "",
        "## T1 十年成长与盈利",
        "",
        "| 年份 | 营收 | 营收同比 | 归母净利 | 净利同比 | 毛利率 | 净利率 | ROE |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in data.get("t1_growth") or []:
        lines.append(
            f"| {r['year']} | {_fmt(r['revenue'])} | {_fmt(r['revenue_yoy'])}% | "
            f"{_fmt(r['net_profit'])} | {_fmt(r['profit_yoy'])}% | "
            f"{_fmt(r['gross_margin_pct'])}% | {_fmt(r['net_margin_pct'])}% | {_fmt(r['roe_pct'])}% |"
        )
    lines += ["", "## T2 十年现金流与股东回报", "",
              "| 年份 | 经营现金流 | 归母净利 | 经营现金流/净利 | 每股分红 | 按现价股息率 |",
              "|---|---|---|---|---|---|"]
    for r in data.get("t2_cash_dividend") or []:
        lines.append(
            f"| {r['year']} | {_fmt(r['ocf'])} | {_fmt(r['net_profit'])} | "
            f"{_fmt(r['ocf_to_profit'])} | {_fmt(r['dps'], 4)} | {_fmt(r['dividend_yield_pct'])}% |"
        )
    lines += ["", "## T2-B 十年资产负债与现金流结构", "",
              "| 年份 | 经营现金流 | 投资现金流 | 筹资现金流 | 自由现金流 | 期末现金 | 总资产 | 总负债 | 资产负债率 | ROA | ROE |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in data.get("t2b_balance") or []:
        lines.append(
            f"| {r['year']} | {_fmt(r['ocf'])} | {_fmt(r['icf'])} | {_fmt(r['fcf'])} | "
            f"{_fmt(r['free_cash_flow'])} | {_fmt(r['end_cash'])} | {_fmt(r['total_assets'])} | "
            f"{_fmt(r['total_liabilities'])} | {_fmt(r['debt_ratio_pct'])}% | "
            f"{_fmt(r['roa_pct'])}% | {_fmt(r['roe_pct'])}% |"
        )
    biz = data.get("t3_business") or {}
    lines += ["", "## T3 主要增长业务", ""]
    if biz.get("groups"):
        lines.append(f"报告期：{biz.get('report_date')}")
        lines.append("")
        for g in biz["groups"]:
            lines.append(f"**{g['type']}**")
            lines.append("")
            lines.append("| 项目 | 收入 | 收入占比 | 毛利率 |")
            lines.append("|---|---|---|---|")
            for it in g["items"]:
                lines.append(f"| {it['name']} | {_fmt(it['income'])} | "
                             f"{_fmt(it['income_ratio'])}% | {_fmt(it['gross_margin'])}% |")
            lines.append("")
    else:
        lines.append("N/A（主营构成数据未返回）")
    ks = data.get("kline_stats") or {}
    lines += ["", f"## 技术面位置（{(ks.get('fq') or '').upper()} 后复权口径）", ""]
    if ks:
        lines.append(
            f"- 区间：{ks.get('start_date')} ~ {ks.get('latest_date')}，最新收盘 {_fmt(ks.get('latest_close'))}\n"
            f"- 区间最高 {_fmt(ks.get('high'))}（{ks.get('high_date')}）/ 最低 {_fmt(ks.get('low'))}（{ks.get('low_date')}）\n"
            f"- 当前处于区间 {_fmt(ks.get('position_pct'))}% 分位；区间年化 {_fmt(ks.get('cagr_pct'))}%；"
            f"最大回撤 {_fmt(ks.get('max_drawdown_pct'))}%；年化波动 {_fmt(ks.get('annual_vol_pct'))}%"
        )
    else:
        lines.append("K 线数据缺失，无法计算位置。")
    lines += ["", "## T4 / T5", "", "需 LLM 研判（前瞻预测与同行对比），当前未生成。", ""]
    if data.get("gaps"):
        lines += ["## 数据缺口", ""] + [f"- {g}" for g in data["gaps"]]
    lines += ["", "> 本页内容基于公开数据与量化分析，仅供参考，不构成投资建议。"]
    return "\n".join(lines)


# ============================================================
# 6. 入口
# ============================================================

def run_analysis(market: str, code: str) -> Dict[str, Any]:
    data = _cached(f"dataset:{market}:{code}", lambda: build_dataset(market, code))
    md = _llm_report(data)
    llm_used = bool(md)
    if not md:
        md = _fallback_markdown(data)
    cfg = C.load_llm_config() if hasattr(C, "load_llm_config") else {}
    return {
        "ok": True,
        "stock": data["stock"],
        "market": market,
        "market_label": data.get("market_label"),
        "report_md": md,
        "llm_used": llm_used,
        "engine": (f"LLM·{cfg.get('model') or ''}" if llm_used else "确定性数据底稿"),
        "engine_note": None if llm_used else (llm.last_error() or "LLM 未配置/未启用"),
        "gaps": data.get("gaps") or [],
        "generated_at": data.get("generated_at"),
    }
