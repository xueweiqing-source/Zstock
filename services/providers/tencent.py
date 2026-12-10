"""腾讯财经：批量行情 / K 线 / 指数兜底

接口：
- `qt.gtimg.cn/q=`        批量快照（A 股 / 港股 / 美股 / 指数），GBK 编码
- `ifzq.gtimg.cn`         日线 K 线（qfq 前复权 / hfq 后复权 / 不复权）

P0-6 修复（2026-12-08 实测，**K 线底座**）：
    WAF 拦的是 `web.ifzq.gtimg.cn` 上的 `fqkline/get` / `hkfqkline/get` 路径（返回 501 +
    `waf.tencent.com` 页面），**同一接口在裸域 `ifzq.gtimg.cn` 上完全正常**，且后复权数值
    与库内历史逐日一致（sz000002 12-07 收盘 1192.786 两边相同）。
    所以复权 K 线改走 host 降级链 `ifzq → web.ifzq → proxy.finance.qq.com/ifzqgtimg`，
    不能再把「web.ifzq 返回 501」当成「复权数据不可用」而降级成不复权——
    那样 A 股 K 线会整段落不了库，回测底座直接停更。

P0-2 修复（2026-12-07 实测）：
    旧代码统一用 `f[46]` 取 PB，但港股 `f[46]` 是**英文名**（如 "TENCENT"），
    float 转换必然失败 → 港股 PB 恒为 None。
    交叉验证（腾讯 f[58] vs 东财 f167，5 只港股全部一致）：
        腾讯控股 2.19 / 汇丰控股 1.43 / 阿里巴巴 1.22 / 美团 2.14 / 中国移动 1.01
    结论：**A股 PB = f[46]，港股 PB = f[58]**。

P0-5 修复（2026-12-08 实测）：
    1. `infer_a_market` 原来把北交所（43/83/87/88/92 号段）判成 SZ → 腾讯拼成 `sz835185`
       返回 `v_pv_none_match`（无数据）。北交所必须用 `bj` 前缀（实测 bj835185/bj920002 有数据）。
    2. 字段布局**按市场分两套**，不能混用：
       - A 股 / 北交所：f[46]=PB，f[47]=**涨停价**，f[48]=**跌停价**（实测 茅台 f[47]=1532.88×1.1、
         万达轴承 f[47]=42.30×1.3），f[58] 恒为 0.0000 **无意义**
       - 港股 / 美股：f[47]=股息率(%)，f[48]/f[49]=52 周最高/最低，f[58]=PB
       旧代码把 f[47]/f[48]/f[49] 当成"股息率 / 52 周高低"对 A 股是**错位脏数据**，
       且 A 股 f[46] 缺失时会回退到 f[58]=0.0000 变成 PB=0.0（虚假值）。
       现改为按市场取字段，缺口一律 None（不估算，符合防幻觉口径）。
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

import config as C
from services.providers.base import http, source_gate, to_float

log = logging.getLogger("providers.tencent")

# 日线 K 线的 host 降级链（2026-12-08 实测）。
# `web.ifzq.gtimg.cn` 上的 fqkline/hkfqkline 路径会被 WAF 拦成 501，
# 裸域 `ifzq.gtimg.cn` 同一接口正常且后复权口径与历史一致；
# `proxy.finance.qq.com/ifzqgtimg` 是第三备（路径前缀不同，所以整段拼进 base）。
KLINE_HOSTS = (
    "https://ifzq.gtimg.cn",
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
)


def _kline_get(path: str, query: str) -> Optional[dict]:
    """按 host 降级链拉日线。`path` 形如 `/appstock/app/fqkline/get`。

    返回解析后的 JSON（dict）；全部 host 都失败时返回 None。
    """
    for idx, base in enumerate(KLINE_HOSTS):
        data = http.get(f"{base}{path}?{query}")
        if isinstance(data, dict) and (data.get("data") or {}):
            if idx > 0:
                log.warning("K 线降级到 %s（web.ifzq 被 WAF 拦）: %s", base, path)
            return data
    return None

# 腾讯行情字段索引（A 股/北交所 与 港股/美股 布局不同，必须分开取）
F_NAME, F_CODE, F_PRICE, F_PREV_CLOSE = 1, 2, 3, 4
F_OPEN = 5                              # 今开（实测 sh000001 f[5]=3600.10，与昨收 f[4] 不同）
F_CHANGE, F_CHANGE_PCT = 31, 32
F_HIGH, F_LOW = 33, 34
F_VOLUME, F_AMOUNT_WAN = 36, 37
F_TURNOVER, F_PE = 38, 39
F_MCAP_FLOAT_YI, F_MCAP_TOTAL_YI = 44, 45
# —— A 股 / 北交所 ——
F_PB_A = 46
F_LIMIT_UP_A, F_LIMIT_DOWN_A = 47, 48   # 涨停价 / 跌停价（北交所 ±30%，主板 ±10%）
# —— 港股 / 美股 ——
F_DIVIDEND_YIELD_HK = 47
F_W52_HIGH_HK, F_W52_LOW_HK = 48, 49
F_PB_HK = 58                            # P0-2 修复

_SYMBOL_PREFIXES = ("sh", "sz", "bj", "hk", "us")
# 北交所号段（实测腾讯 bj 前缀可取到数据）；92 必须先于 9 判断（9 开头是沪市 B 股）
_BJ_PREFIX2 = ("43", "83", "87", "88", "92")


def infer_a_market(code: str) -> str:
    """按代码段推断 A 股市场：SH / SZ / BJ（P0-5 修复：原来北交所被误判成 SZ）

    - 北交所：43 / 83 / 87 / 88 / 92 号段，以及 4 / 8 开头的 6 位代码（沪深不用这两个号段）
    - 沪市：6 开头（主板/科创 688）、9 开头（B 股 900xxx）
    - 深市：其余（00 / 30 / 200 …）
    """
    c = (code or "").strip()
    if c[:2] in _BJ_PREFIX2 or c[:1] in ("4", "8"):
        return "BJ"
    return "SH" if c[:1] in ("6", "9") else "SZ"


def market_from_symbol(symbol: str) -> Optional[str]:
    """从腾讯 symbol（sh600519 / bj920002 / hk00700 / usAAPL）反推市场。"""
    s = (symbol or "").strip().lower()
    for p in _SYMBOL_PREFIXES:
        if s.startswith(p):
            return p.upper()
    return None


def to_tencent_symbol(market: str, code: str) -> str:
    m = (market or "").upper()
    if m == "HK":
        return f"hk{code}"
    if m == "SH":
        return f"sh{code}"
    if m == "SZ":
        return f"sz{code}"
    if m == "BJ":
        return f"bj{code}"
    if m == "US":
        return f"us{code}"
    # 兜底：A / CN / 空 → 按代码段推断（含北交所）
    return infer_a_market(code).lower() + code


def kline_fq_supported(market: str) -> bool:
    """该市场是否支持前/后复权 K 线。

    北交所腾讯只返回 `day`（不复权），没有 qfqday/hfqday —— 调用方必须按"不复权"
    落库/展示，**不能把不复权数据标成 hfq**（口径污染）。
    """
    return (market or "").upper() != "BJ"


def parse_quote(raw_line: str, market: str = "") -> Optional[dict]:
    """解析腾讯 qt.gtimg.cn 单行行情。

    market 留空时从行首 symbol（`v_bj920002=...`）自动识别；识别不到按 A 股布局兜底。
    """
    if "=" not in raw_line:
        return None
    head, body = raw_line.split("=", 1)
    body = body.strip().strip(";").strip('"')
    if not body:
        return None
    f = body.split("~")
    if len(f) < 50:
        return None

    sym = head.strip()
    if sym.lower().startswith("v_"):
        sym = sym[2:]
    mkt = (market or market_from_symbol(sym) or "").upper()
    # A 股布局（含未知/指数）：PB=f[46]、涨跌停=f[47]/f[48]、无股息率与 52 周
    is_a_layout = mkt in ("SH", "SZ", "BJ", "")

    def _ff(idx: int) -> Optional[float]:
        if idx >= len(f):
            return None
        return to_float(f[idx])

    try:
        price = _ff(F_PRICE)
        prev = _ff(F_PREV_CLOSE)
        pe = _ff(F_PE)
        if is_a_layout:
            pb = _ff(F_PB_A)
            limit_up, limit_down = _ff(F_LIMIT_UP_A), _ff(F_LIMIT_DOWN_A)
            dividend_yield = None      # A 股该位置是涨停价，不是股息率
            w52_high = w52_low = None  # A 股无 52 周高低（f[48] 是跌停价）
        else:
            pb = _ff(F_PB_HK)
            limit_up = limit_down = None
            dividend_yield = _ff(F_DIVIDEND_YIELD_HK)
            w52_high, w52_low = _ff(F_W52_HIGH_HK), _ff(F_W52_LOW_HK)
        # 合理性过滤：异常值视为缺口，不估算
        if pe is not None and (pe < -500 or pe > 2000):
            pe = None
        if pb is not None and (pb <= 0 or pb > 200):
            pb = None   # 0 / 负值是"无数据"占位，不是真实 PB
        return {
            "name": f[F_NAME] if len(f) > F_NAME else "",
            "code": f[F_CODE] if len(f) > F_CODE else "",
            "market": mkt or infer_a_market(f[F_CODE] if len(f) > F_CODE else ""),
            "price": price,
            "prev_close": prev,
            "open": _ff(F_OPEN),
            "change_pct": _ff(F_CHANGE_PCT),
            "change": _ff(F_CHANGE),
            "high": _ff(F_HIGH),
            "low": _ff(F_LOW),
            "volume": _ff(F_VOLUME),
            "amount_wan": _ff(F_AMOUNT_WAN),
            "turnover": _ff(F_TURNOVER),
            "pe_ttm": pe,
            "pb": pb,
            "mcap_float_yi": _ff(F_MCAP_FLOAT_YI),
            "mcap_yi": _ff(F_MCAP_TOTAL_YI),
            "dividend_yield": dividend_yield,
            "w52_high": w52_high,
            "w52_low": w52_low,
            # f[30] = 行情时间，**市场本地时间**；A 股 `20261208144118`、美股 `2026-12-07 16:48:23`
            "quote_time": f[30].strip() if len(f) > 30 else None,
            "limit_up": limit_up,
            "limit_down": limit_down,
        }
    except (ValueError, IndexError):
        return None


@source_gate("tencent", {})
def fetch_quotes_batch(pairs: List[tuple]) -> Dict[str, dict]:
    """批量行情。pairs: [(market, code), ...]，返回 {code: quote_dict}

    腾讯限流宽松（实测 0.2s 返回），是东财被限流时的首选降级源。
    50 只/批，与 1.x 保持一致。
    """
    result: Dict[str, dict] = {}
    batch_size = 50
    for i in range(0, len(pairs), batch_size):
        chunk = pairs[i:i + batch_size]
        symbols = ",".join(to_tencent_symbol(m, c) for m, c in chunk)
        text = http.get(f"https://qt.gtimg.cn/q={symbols}")
        if not isinstance(text, str):
            continue
        for line in text.splitlines():
            q = parse_quote(line)
            if q and q.get("code"):
                result[q["code"]] = q
    return result


def _parse_kline_rows(rows: List[list]) -> List[dict]:
    """把腾讯返回的 K 线数组统一成 [{date, open, close, high, low, volume}]（升序）。

    `fqkline` / `kline` 两个接口的行格式一致（[日期, 开, 收, 高, 低, 量]），
    解析只留一份，避免两处口径漂移。
    """
    out = []
    for r in rows or []:
        try:
            out.append({
                "date": r[0],
                "open": float(r[1]),
                "close": float(r[2]),
                "high": float(r[3]),
                "low": float(r[4]),
                "volume": float(r[5]) if len(r) > 5 and r[5] not in ("", None) else 0.0,
            })
        except (ValueError, IndexError, TypeError):
            continue
    return out


def _fetch_plain_kline(market: str, code: str, days: int,
                       start: str = "", end: str = "") -> List[dict]:
    """不复权日线（`kline/kline` 接口）。指数与个股都支持，**不需要复权参数**。

    这是 `fqkline` 拿不到时的降级通道。指数**只能**走这里
    （`fqkline` 不支持指数，会静默返回空）。
    """
    symbol = to_tencent_symbol(market, code)
    data = _kline_get("/appstock/app/kline/kline",
                      f"param={symbol},day,{start},{end},{days}")
    if not isinstance(data, dict):
        return []
    node = (data.get("data") or {}).get(symbol) or {}
    return _parse_kline_rows(node.get("day") or [])


@source_gate("tencent", [])
def fetch_kline_ex(market: str, code: str, days: int = C.KLINE_DAYS,
                   fq: str = "qfq", start: str = "", end: str = "") -> Dict[str, Any]:
    """个股日线 + **实际生效的复权口径**。返回 `{"rows": [...], "fq": "qfq"|"hfq"|""}`。

    为什么要把口径一起返回：`fqkline` 可能拿不到（北交所本来就不支持复权；
    或接口被 WAF 拦），此时会降级到不复权通道。调用方**落库/展示必须按返回的
    `fq` 如实标注**，不能写死成请求时的 `fq` —— 否则不复权数据会被标成后复权，
    回测口径就被污染了（这个错比"没有数据"更危险）。

    `fq` 为请求口径；实际拿不到对应复权数据时返回 `""`（不复权）。
    """
    fq_key = f"{fq}day" if fq else "day"
    if market == "HK":
        symbol = f"hk{code}"
        path = "/appstock/app/hkfqkline/get"
    else:
        symbol = to_tencent_symbol(market, code)
        path = "/appstock/app/fqkline/get"
    data = _kline_get(path, f"param={symbol},day,{start},{end},{days},{fq}")
    rows: List[list] = []
    actual = ""
    if isinstance(data, dict):
        node = (data.get("data") or {}).get(symbol) or {}
        rows = node.get(fq_key) or []
        if rows:
            actual = fq
        else:
            # 同一响应里落到 day（不复权）：北交所恒如此，其它市场是 fq 参数无效
            rows = node.get("day") or node.get("qfqday") or []
            if rows and fq and not kline_fq_supported(market):
                log.warning("%s %s 不支持 %s 复权，已按不复权返回（勿标成 %s）",
                            market, code, fq, fq)

    if not rows:
        # 复权接口整体不可用（WAF / 限流）→ 降级不复权通道，避免技术面整块失效
        rows_plain = _fetch_plain_kline(market, code, days, start, end)
        if rows_plain:
            log.warning("%s %s 复权 K 线不可用（fqkline 被拦或无数据），"
                        "已降级为不复权（fq_type 必须标空）", market, code)
            return {"rows": rows_plain, "fq": ""}
        return {"rows": [], "fq": ""}

    return {"rows": _parse_kline_rows(rows), "fq": actual}


@source_gate("tencent", [])
def fetch_kline(market: str, code: str, days: int = C.KLINE_DAYS,
                fq: str = "qfq", start: str = "", end: str = "") -> List[dict]:
    """**个股**日线。返回 [{date, open, close, high, low, volume}, ...] 升序。

    fq: 'qfq'=前复权（默认，当期分析用）/ 'hfq'=后复权（落库用，历史值稳定）
        / ''=不复权。start/end 为 'YYYY-MM-DD'，给出后按区间抓取（历史回补用），
        days 为返回根数上限。

    只关心 K 线本身、不落库的调用方用这个；**要把数据落库的调用方必须用
    `fetch_kline_ex` 拿实际口径**，否则降级时会把不复权数据标成复权。

    注意：**北交所（BJ）腾讯只提供不复权 `day`**，请求 qfq/hfq 也会落到 day。
    **指数不要用这个函数**（`fqkline` 不支持指数，会静默返回空），用 `fetch_index_kline()`。
    """
    return fetch_kline_ex(market, code, days, fq, start, end)["rows"]


@source_gate("tencent", [])
def fetch_index_kline(market: str = "SH", code: str = "000001", days: int = 120,
                      start: str = "", end: str = "") -> List[dict]:
    """**指数**日线（升序）。指数没有复权概念，固定不复权。

    为什么要单独一个函数：腾讯的 `appstock/app/fqkline/get`（个股复权 K 线）
    **不支持指数**——传 `sh000001 / hkHSI` 会返回 `data=None`，`fetch_kline`
    里 `node.get(...)` 全部落空，最终**静默返回空列表**（不报错）。
    指数的 K 线要走 `appstock/app/kline/kline`。

    2026-12-08 实测：`sh000001` / `sz399001` / `hkHSI` 走本接口各返回 640 根
    （2024-04 至今），足够反推交易日历。
    """
    return _fetch_plain_kline(market, code, days, start, end)


@source_gate("tencent", [])
def fetch_index_batch(codes: Dict[str, str]) -> List[Dict]:
    """指数快照兜底。codes: {腾讯symbol: 规范名}，如 {"hkHSI": "恒生指数"}"""
    if not codes:
        return []
    symbols = ",".join(codes.keys())
    text = http.get(f"https://qt.gtimg.cn/q={symbols}")
    rows: List[Dict] = []
    if not isinstance(text, str):
        return rows
    for line in text.splitlines():
        q = parse_quote(line)
        if not q or q.get("price") is None:
            continue
        sym = line.split("=")[0].split("_")[-1].strip()
        name = codes.get(sym) or q.get("name") or sym
        rows.append({
            "name": name, "price": q["price"],
            "change_pct": q["change_pct"], "change": q["change"],
            "open": q.get("open"), "prev_close": q.get("prev_close"),
            "high": q.get("high"), "low": q.get("low"),
            "quote_time_raw": q.get("quote_time"),
            "code": q["code"], "volume_wan": None, "amount_yi": None,
            "source": C.SRC_TENCENT,
        })
    return rows
