"""腾讯财经：批量行情 / K 线 / 指数兜底

接口：
- `qt.gtimg.cn/q=`        批量快照（A 股 / 港股 / 美股 / 指数），GBK 编码
- `web.ifzq.gtimg.cn`     日线 K 线（qfq 前复权 / hfq 后复权 / 不复权）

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
from services.providers.base import http, to_float

log = logging.getLogger("providers.tencent")

# 腾讯行情字段索引（A 股/北交所 与 港股/美股 布局不同，必须分开取）
F_NAME, F_CODE, F_PRICE, F_PREV_CLOSE = 1, 2, 3, 4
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
            "limit_up": limit_up,
            "limit_down": limit_down,
        }
    except (ValueError, IndexError):
        return None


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


def fetch_kline(market: str, code: str, days: int = C.KLINE_DAYS,
                fq: str = "qfq", start: str = "", end: str = "") -> List[dict]:
    """日线 K 线。返回 [{date, open, close, high, low, volume}, ...] 升序。

    fq: 'qfq'=前复权（默认，当期分析用）/ 'hfq'=后复权（落库用，历史值稳定）
        / ''=不复权。start/end 为 'YYYY-MM-DD'，给出后按区间抓取（历史回补用），
        days 为返回根数上限。

    注意：**北交所（BJ）腾讯只提供不复权 `day`**，请求 qfq/hfq 也会落到 day。
    调用方必须用 `kline_fq_supported(market)` 判断，不能把返回数据标成 hfq/qfq。
    """
    fq_key = f"{fq}day" if fq else "day"
    if market == "HK":
        symbol = f"hk{code}"
        base = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"
    else:
        symbol = to_tencent_symbol(market, code)
        base = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    url = f"{base}?param={symbol},day,{start},{end},{days},{fq}"
    data = http.get(url)
    if not isinstance(data, dict):
        return []
    node = (data.get("data") or {}).get(symbol) or {}
    rows = node.get(fq_key)
    if not rows:
        # 落到 day（不复权）：北交所恒如此；其它市场是 fq 参数无效时的兜底
        if not kline_fq_supported(market) and fq:
            log.warning("%s %s 不支持 %s 复权，已返回不复权数据（调用方勿标成 %s）",
                        market, code, fq, fq)
        elif fq:
            log.debug("%s %s 未返回 %s，回退不复权 day", market, code, fq_key)
        rows = node.get("day") or node.get("qfqday") or []

    out = []
    for r in rows:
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
            "code": q["code"], "volume_wan": None, "amount_yi": None,
            "source": C.SRC_TENCENT,
        })
    return rows
