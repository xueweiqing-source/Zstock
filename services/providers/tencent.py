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
       - 港股：f[47]=股息率(%)，f[48]/f[49]=52 周最高/最低，f[58]=PB
       旧代码把 f[47]/f[48]/f[49] 当成"股息率 / 52 周高低"对 A 股是**错位脏数据**，
       且 A 股 f[46] 缺失时会回退到 f[58]=0.0000 变成 PB=0.0（虚假值）。
       现改为按市场取字段，缺口一律 None（不估算，符合防幻觉口径）。

美股布局独立（2026-12-10 实测，PRD §6.3.3 / Q10 结论）：
    上面 P0-5 曾把美股与港股归为一套，**这是错的**。东财 detail 逐值交叉验证：
        PB    美股 f[51]（AAPL 45.67 / MSFT 7.23 / TSLA 15.45 / JPM 2.36，与东财 f167 吻合）
              旧代码取港股位 f[58] → 34.61 / 20.15 / 2.21 / 1.36，全错
        股息率 美股 f[52]（AAPL 0.30）；旧代码取 f[47]=8.98 是别的东西
        52 周  美股 f[48]/f[49] 与港股同位（4 只标的与东财 f174/f175 吻合）
        f[35]=USD 币种、f[46]=英文名 —— 港股这两位分别是价格与英文简称
    另：美股 f[2] 自带交易所后缀（AAPL.OQ / JPM.N），`code` 必须归一到裸代码，
    否则 fetch_quotes_batch 的 key 与库内主键对不上，美股整片取不到。
    美股 K 线**腾讯通道已退化**（只回 2 根：2011-06-02 + 当日），改走东财，见 eastmoney.fetch_us_kline。
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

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
# —— 港股 ——
F_DIVIDEND_YIELD_HK = 47
F_W52_HIGH_HK, F_W52_LOW_HK = 48, 49
F_PB_HK = 58                            # P0-2 修复
# —— 美股（**独立布局，不能套用港股**；2026-12-10 东财 detail 逐值交叉验证）——
# 原来 US 走 else 分支按港股取，PB 取 f[58]、股息率取 f[47]，全是错的：
#   AAPL 真实 PB=45.67（f[51]），旧代码取 f[58]=34.61
#   MSFT 真实 PB=7.23 （f[51]），旧代码取 f[58]=20.15
#   TSLA 真实 PB=15.45（f[51]），旧代码取 f[58]=2.21
#   AAPL 真实股息率≈0.30（f[52]），旧代码取 f[47]=8.98（那是别的东西）
F_PB_US = 51
F_DIVIDEND_YIELD_US = 52
F_W52_HIGH_US, F_W52_LOW_US = 48, 49    # 与港股同位（实测 4 只标的与东财 f174/f175 吻合）
F_CURRENCY_US = 35                      # 'USD'，美股独有；港股该位是价格
F_NAME_EN_US = 46                       # 英文名（Apple Inc.）；港股该位是英文简称
F_PE_US = 39                            # 与 A/港股同位；f[41] 是另一口径（AAPL 39.23 vs TSLA 323.17）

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


# 美股交易所后缀（腾讯 f[2] 实测）：.OQ=纳斯达克 .N=纽交所 .A/.P/.AM=美交所
# **只有这几个才是交易所后缀**；`BRK.B` 的点号是代码本身的一部分（B 类股），
# 不能见点就切，否则 BRK.B 会被切成 BRK —— 那是另一只股票（A 类股）。
# `AM` 是 2026-12-10 补测发现的（`SPY.AM` / ARCA 挂牌 ETF）：漏了它会让
# us_strip_exchange('SPY.AM') 保留整串，拼出 `usSPY.AM` → 腾讯回 pv_none_match，
# 整批 ETF 快照取不到。
_US_EXCHANGE_SUFFIXES = ("OQ", "N", "A", "P", "AM", "O", "K", "Z")


def us_strip_exchange(code: str) -> Tuple[str, Optional[str]]:
    """美股代码 → `(裸代码, 交易所后缀)`。

    `AAPL.OQ` → ('AAPL', 'OQ')；`JPM.N` → ('JPM', 'N')；
    `BRK.B`   → ('BRK.B', None)  ← B 是股票类别不是交易所，**保留**
    `AAPL`    → ('AAPL', None)

    与东财 `_us_secid` 的后缀口径保持一致；两边都要能处理 BRK.B 这类。
    """
    c = (code or "").strip().upper()
    if "." not in c:
        return c, None
    base, suf = c.rsplit(".", 1)
    if suf in _US_EXCHANGE_SUFFIXES and base:
        return base, suf
    return c, None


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
        # **两套代码口径必须在这里桥接**（2026-12-10 实测）：
        #   东财清单落库用下划线（`BRK_B`，库内 534 只），腾讯只认点号（`usBRK.B`）；
        #   `usBRK_B` / `usBRKB` 一律回 pv_none_match。
        # 反过来用户可能贴腾讯原始写法 `AAPL.OQ`，`usAAPL.OQ` 同样 pv_none_match，
        # 必须先剥交易所后缀。不处理这两点，类别股与整批 ETF 快照全空。
        base, _ex = us_strip_exchange(code)
        return "us" + base.replace("_", ".")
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
    is_us = mkt == "US"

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
        elif is_us:
            # 美股独立布局：PB=f[51]、股息率=f[52]（详见常量处实测记录）。
            # 美股无涨跌停（有熔断机制，不是固定价格限制），一律 None 不编。
            pb = _ff(F_PB_US)
            limit_up = limit_down = None
            dividend_yield = _ff(F_DIVIDEND_YIELD_US)
            w52_high, w52_low = _ff(F_W52_HIGH_US), _ff(F_W52_LOW_US)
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
        # —— 量 / 额 / 市值的**单位随市场变**（2026-12-10 东财逐值交叉验证）——
        # 只有 A 股是「手 / 万元 / 亿元」；港股与美股都是「股 / 本币元 / 亿本币」。
        #   港股 00700：f[37]=5,211,396,745.59 vs 东财 f48=5,211,396,864 HKD → 比值 1.0（元）
        #              f[45]=31762.4101    vs 东财 f116=3,176,241,013,766.6 → 比值 1e8（亿）
        #              09988 / 01024 同样比值 1.0 / 1e8（三只互证，非偶然）
        #   美股 AAPL：f[37]=11,144,489,792 vs 东财同口径 → 美元（元）
        #              f[45]=51192.51753  vs f116=5,119,251,753,140 USD → 1e8（亿）
        #   A 股 600519：f[37]=442491 vs 东财 f48=4,424,914,467 CNY → 比值 1e4（确是万元）
        #              amt/(vol×price)=0.0100=1/100 → 确是「手」
        # **港股此前一直按 A 股单位展示，成交额虚报 1 万倍**（52 万亿港元），
        # 是随美股底座一并查出并修掉的存量口径 bug，不是新引入的。
        volume = _ff(F_VOLUME)
        amount_wan = _ff(F_AMOUNT_WAN)
        mcap_float_yi = _ff(F_MCAP_FLOAT_YI)
        mcap_yi = _ff(F_MCAP_TOTAL_YI)
        if is_us:
            volume_unit, amount_unit, mcap_unit = "股", "万美元", "亿美元"
        elif mkt == "HK":
            volume_unit, amount_unit, mcap_unit = "股", "万港元", "亿港元"
        else:
            volume_unit, amount_unit, mcap_unit = "手", "万元", "亿元"
        if is_us or mkt == "HK":
            # **只有成交额需要换算，市值不需要**（2026-12-10 逐值核算，别搞反）：
            #   f[37] 成交额是「元」→ /1e4 得「万元」，与字段名 amount_wan 对齐；
            #   f[44]/f[45] 市值**本来就是「亿」**（AAPL 51192.52 亿美元 = 5.12 万亿美元，
            #   东财 f116=5,119,251,753,140 USD ÷ 51192.52 = 1e8 证实），
            #   再 /1e4 会把市值缩小 1 万倍（5.12 亿美元）。
            # 字段名带单位后缀是历史契约，不改名以免动全部调用方；单位由 *_unit + currency 表达。
            amount_wan = amount_wan / 1e4 if amount_wan is not None else None

        raw_code = f[F_CODE] if len(f) > F_CODE else ""
        # 美股 f[2] 自带交易所后缀（`AAPL.OQ` / `JPM.N` / `BRK.B`）。
        # **code 统一归一到裸代码**，与 stock_master / watchlist / klines 的主键一致；
        # 原始串另存 raw_code，东财 secid 定位交易所时要用（见 EM._us_secid）。
        # 不这么做的后果：fetch_quotes_batch 返回 {'AAPL.OQ': ...}，
        # 所有按裸代码取值的调用方（自选池/预测/K线）美股整片取不到。
        code = us_strip_exchange(raw_code)[0] if is_us else raw_code
        return {
            "name": f[F_NAME] if len(f) > F_NAME else "",
            "code": code,
            "raw_code": raw_code if is_us else None,
            "name_en": (f[F_NAME_EN_US].strip()
                        if is_us and len(f) > F_NAME_EN_US else None),
            # 币种：美股快照自带 f[35]='USD'；A 股/港股快照没有该字段
            # （港股 f[35] 是价格），按市场制度事实给 CNY/HKD —— 这是事实不是估算。
            "currency": (f[F_CURRENCY_US].strip()
                         if is_us and len(f) > F_CURRENCY_US else None)
                        or {"SH": "CNY", "SZ": "CNY", "BJ": "CNY", "HK": "HKD"}.get(mkt),
            "market": mkt or infer_a_market(raw_code),
            "price": price,
            "prev_close": prev,
            "open": _ff(F_OPEN),
            "change_pct": _ff(F_CHANGE_PCT),
            "change": _ff(F_CHANGE),
            "high": _ff(F_HIGH),
            "low": _ff(F_LOW),
            "volume": volume,
            "amount_wan": amount_wan,
            "turnover": _ff(F_TURNOVER),
            "pe_ttm": pe,
            "pb": pb,
            "mcap_float_yi": mcap_float_yi,
            "mcap_yi": mcap_yi,
            # 单位随市场变，调用方据此标注（美股 股/万美元/亿美元）
            "volume_unit": volume_unit,
            "amount_unit": amount_unit,
            "mcap_unit": mcap_unit,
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
        # 腾讯口径 → 请求口径 的索引。
        # **类别股必须桥接**：库内主键是 `BRK_B`（东财清单下划线），
        # 腾讯回的 f[2] 是 `BRK.B.N` → parse_quote 归一成 `BRK.B`。
        # 若直接用 q["code"] 建 key，调用方按 `BRK_B` 取永远 MISS，
        # 534 只带下划线的美股（含热点 #62 伯克希尔B）自选/详情全空。
        alias: Dict[str, str] = {}
        for m, c in chunk:
            if (m or "").upper() != "US":
                continue
            base, _ex = us_strip_exchange(c)
            alias[base.replace("_", ".")] = c        # BRK.B → BRK_B
            alias[base] = c                          # AAPL  → AAPL
        for line in text.splitlines():
            q = parse_quote(line)
            if not q or not q.get("code"):
                continue
            key = alias.get(q["code"], q["code"])
            result[key] = q
            # 同时保留腾讯归一写法，方便按 `BRK.B` 直接取用的调用方（两种写法都能命中）
            if key != q["code"]:
                result.setdefault(q["code"], q)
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
    # 短超时 + 不重试：指数有 index_daily 兜底，等不到就如实标 stale（P2-2）
    text = http.get(f"https://qt.gtimg.cn/q={symbols}",
                    retries=1, timeout=C.INDEX_HTTP_TIMEOUT)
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
