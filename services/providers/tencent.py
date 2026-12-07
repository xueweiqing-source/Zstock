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
    另确认 f[47] 是**股息率**（汇丰 4.59% / 中移动 6.98% / 美团 0%），不是 PB。
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

import config as C
from services.providers.base import http, to_float

log = logging.getLogger("providers.tencent")

# 腾讯行情字段索引（A 股 / 港股布局不同，PB 与市值必须分开取）
F_NAME, F_CODE, F_PRICE, F_PREV_CLOSE = 1, 2, 3, 4
F_CHANGE, F_CHANGE_PCT = 31, 32
F_HIGH, F_LOW = 33, 34
F_VOLUME, F_AMOUNT_WAN = 36, 37
F_TURNOVER, F_PE = 38, 39
F_MCAP_FLOAT_YI, F_MCAP_TOTAL_YI = 44, 45
F_PB_A = 46          # A 股 PB
F_DIVIDEND_YIELD = 47
F_W52_HIGH, F_W52_LOW = 48, 49
F_PB_HK = 58         # 港股 PB（P0-2 修复）


def infer_a_market(code: str) -> str:
    """按代码段推断沪深：6/9 开头→SH，其余（00/30/12…）→SZ"""
    return "SH" if code[:1] in ("6", "9") else "SZ"


def to_tencent_symbol(market: str, code: str) -> str:
    m = (market or "").upper()
    if m == "HK":
        return f"hk{code}"
    if m == "SH":
        return f"sh{code}"
    if m == "SZ":
        return f"sz{code}"
    if m == "US":
        return f"us{code}"
    # 兜底：A / CN / 空 → 按代码段推断
    return ("sh" if infer_a_market(code) == "SH" else "sz") + code


def parse_quote(raw_line: str) -> Optional[dict]:
    """解析腾讯 qt.gtimg.cn 单行行情。字段索引 A/港略有差异，做防御式提取。"""
    if "=" not in raw_line:
        return None
    body = raw_line.split("=", 1)[1].strip().strip(";").strip('"')
    if not body:
        return None
    f = body.split("~")
    if len(f) < 50:
        return None

    def _ff(idx: int) -> Optional[float]:
        if idx >= len(f):
            return None
        return to_float(f[idx])

    try:
        price = _ff(F_PRICE)
        prev = _ff(F_PREV_CLOSE)
        pe = _ff(F_PE)
        # P0-2：A 股 PB 在 f[46]，港股在 f[58]（f[46] 是英文名）
        pb = _ff(F_PB_A)
        if pb is None:
            pb = _ff(F_PB_HK)
        # 合理性过滤：异常值视为缺口，不估算
        if pe is not None and (pe < -500 or pe > 2000):
            pe = None
        if pb is not None and (pb < -50 or pb > 200):
            pb = None
        return {
            "name": f[F_NAME] if len(f) > F_NAME else "",
            "code": f[F_CODE] if len(f) > F_CODE else "",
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
            "dividend_yield": _ff(F_DIVIDEND_YIELD),
            "mcap_float_yi": _ff(F_MCAP_FLOAT_YI),
            "mcap_yi": _ff(F_MCAP_TOTAL_YI),
            "w52_high": _ff(F_W52_HIGH),
            "w52_low": _ff(F_W52_LOW),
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
    rows = node.get(fq_key) or node.get("day") or node.get("qfqday") or []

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
