"""东方财富：人气榜 / 港股榜 / F10 财务 / 7x24 快讯 / 指数

⚠️ **东财 push2 是 IP 级限流**（PRD §11.2.3 坑 10，2026-12-07 三次实测触发）：
    连续高频请求后整个 `push2.eastmoney.com` 会返回 `RemoteDisconnected`
    （0.1s 内快速断开，非超时），`clist` / `ulist.np` 一起失效，约 25-30 分钟自愈。
    所以本模块所有请求都走 `base.http`（带 host 级熔断），并且**所有对外函数
    都必须由调用方准备降级源**（腾讯限流宽松，实测 0.2s 返回）。

接口：
- `emappdata.eastmoney.com`      人气榜（POST）
- `push2.eastmoney.com`          榜单 clist / 指数 ulist.np / 个股详情 stock/get
  - 榜单 clist 有 host 降级链 `push2 → push2delay → push2delay2`（延时行情，见 CLIST_HOSTS）
- `datacenter.eastmoney.com`     F10 主要财务指标
- `np-listapi.eastmoney.com`     7x24 快讯
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import config as C
from services.providers.base import http, now_iso, source_gate, to_float

log = logging.getLogger("providers.eastmoney")

EM_HEADERS = {"User-Agent": C.USER_AGENT, "Referer": "https://quote.eastmoney.com/"}

# clist 榜单的 host 降级链（2026-12-08 实测）。
# `push2` 被 IP 级限流时整站 `RemoteDisconnected`；`push2delay` / `push2delay2`
# 是延时行情域名，此时仍可用。**延时口径约落后实时 15 分钟**：收盘后排序与实时一致，
# 盘中取的成交额/涨幅榜会滞后，所以降级时必须把「延时」写进 source_detail，不能冒充实时。
CLIST_HOSTS = (
    "push2.eastmoney.com",
    "push2delay.eastmoney.com",
    "push2delay2.eastmoney.com",
)

# stock/get（个股详情）的 host 降级链（2026-12-09 实测修正）。
# 旧注释说"延时域名只代理 clist，stock/get 返回空"——**实测不成立**：
# push2delay / push2delay2 上 stock/get 正常返回 f43/f174/f175（沪深港美北全覆盖）。
# 所以详情类请求也走降级链，主域被限流时不至于整块失效。
# **52 周高低（f174/f175）是日级统计量，延时 15 分钟不影响其值**，可安全降级；
# 但 f43（现价）在延时域名上是滞后的，调用方要价格必须用腾讯实时快照，不能取这里的。
DETAIL_HOSTS = CLIST_HOSTS

# 上次成功的 clist host（进程内 sticky，见 _fetch_clist）
_CLIST_OK_HOST: Optional[str] = None


def _fetch_clist(query: str) -> Tuple[Optional[dict], bool]:
    """按 host 降级链拉 clist 榜单。

    返回 `(data, is_delayed)`；全部失败返回 `(None, False)`。

    **进程内 sticky host**：全量主数据同步要翻上百页，每页都先撞一次已死的 `push2`
    会把单页耗时从 2s 拉到 8s（实测 228 页差出 20 分钟）。所以记住上次成功的 host
    并优先用它，只有它失效时才重新从链头试。
    """
    global _CLIST_OK_HOST
    order = list(CLIST_HOSTS)
    if _CLIST_OK_HOST in order:
        order.remove(_CLIST_OK_HOST)
        order.insert(0, _CLIST_OK_HOST)
    for host in order:
        data = http.get(f"https://{host}/api/qt/clist/get{query}")
        diff = ((data or {}).get("data") or {}).get("diff")
        if diff:
            if host != CLIST_HOSTS[0]:
                log.debug("clist 走 %s（延时行情域名）: %s", host, query[:70])
            if host != _CLIST_OK_HOST:
                _CLIST_OK_HOST = host
            return data["data"], host != CLIST_HOSTS[0]
    _CLIST_OK_HOST = None
    return None, False


def em_secucode(market: str, code: str) -> str:
    """东财 secucode：600519.SH / 00700.HK / 920002.BJ"""
    m = (market or "").upper()
    if m in ("HK", "SH", "SZ", "BJ"):
        return f"{code}.{m}"
    from services.providers.tencent import infer_a_market
    return f"{code}.{infer_a_market(code)}"


def em_secid(market: str, code: str) -> str:
    """东财 secid：1.600519 / 116.00700 / 0.920002

    北交所与深市同为 `0.` 前缀（实测 0.920002 有数据、1.920002 返回 None）。
    """
    m = (market or "").upper()
    if m == "HK":
        return f"116.{code}"
    if m == "SH":
        return f"1.{code}"
    if m in ("SZ", "BJ"):
        return f"0.{code}"
    if m == "US":
        return f"105.{code}"
    from services.providers.tencent import infer_a_market
    return f"{'1' if infer_a_market(code) == 'SH' else '0'}.{code}"


# ============================================================
# 1. 热股池
# ============================================================

@source_gate("eastmoney", [])
def fetch_popularity(market: str = "", page_size: int = 100) -> List[dict]:
    """东方财富人气榜（沪深）。返回 [{code, market, rank, source, source_detail}]"""
    url = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"
    data = http.post_json(url, {
        "appId": "appId01",
        "globalId": "786e4c21-70dc-435a-93bb-38",
        "marketType": market,
        "pageNo": 1,
        "pageSize": page_size,
    })
    out: List[dict] = []
    if not data or data.get("code") != 0:
        return out
    for item in data.get("data") or []:
        sc = (item.get("sc") or "").upper()  # 形如 SH600487 / SZ002085 / BJ920002
        if len(sc) < 3:
            continue
        prefix, code = sc[:2], sc[2:]
        from services.providers.tencent import infer_a_market
        out.append({
            "code": code,
            # 前缀不是 SH/SZ/BJ 时按代码段推断（原来一律兜底成 SZ）
            "market": prefix if prefix in ("SH", "SZ", "BJ") else infer_a_market(code),
            "rank": item.get("rk"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "人气榜",
        })
    return out


@source_gate("eastmoney", [])
def fetch_hk_by_amount(page_size: int = 100) -> List[dict]:
    """港股热点代理：成交额榜（人气榜接口不覆盖港股，如实标注代理口径）"""
    query = (
        f"?pn=1&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f6"
        "&fs=m:116+t:3,m:116+t:4&fields=f2,f3,f5,f6,f12,f14"
    )
    data, delayed = _fetch_clist(query)
    out: List[dict] = []
    if not data:
        return out
    for i, item in enumerate(data.get("diff") or [], 1):
        out.append({
            "code": str(item.get("f12") or "").zfill(5),
            "market": "HK",
            "rank": i,
            "name": item.get("f14"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "成交额榜（热度代理，延时行情）" if delayed else "成交额榜（热度代理）",
            "amount": item.get("f6"),
        })
    return out


@source_gate("eastmoney", [])
def fetch_us_by_amount(page_size: int = 100) -> List[dict]:
    """美股热点代理：成交额榜（PRD §6.3.2）。

    美股没有「人气榜」这类接口，成交额是唯一可得的公开热度代理，
    与港股同口径，`source_detail` 如实标注「热度代理」而不是冒充真实人气。

    2026-12-10 实测：m:105/106/107 合计 13909 只，成交额榜前列为
    MU / NVDA / SPY / QQQ / TSLA / MSFT —— **含 ETF**（SPY/QQQ 属 m:107/105）。
    ETF 本身就是美股交投最活跃的标的，纳入热点符合"热度"语义，不做剔除。
    """
    query = (
        f"?pn=1&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f6"
        f"&fs={STOCK_LIST_FS['US']}&fields=f2,f3,f5,f6,f12,f13,f14"
    )
    data, delayed = _fetch_clist(query)
    out: List[dict] = []
    if not data:
        return out
    for i, item in enumerate(data.get("diff") or [], 1):
        code = str(item.get("f12") or "").strip().upper()
        if not code:
            continue
        out.append({
            "code": code,
            "market": "US",
            "rank": i,
            "name": item.get("f14"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "成交额榜（热度代理，延时行情）" if delayed else "成交额榜（热度代理）",
            "amount": item.get("f6"),
        })
    return out


@source_gate("eastmoney", [])
def fetch_hk_by_change(page_size: int = 50) -> List[dict]:
    """港股热点代理补充：涨幅榜"""
    query = (
        f"?pn=1&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f3"
        "&fs=m:116+t:3,m:116+t:4&fields=f2,f3,f6,f12,f14"
    )
    data, delayed = _fetch_clist(query)
    out: List[dict] = []
    if not data:
        return out
    for i, item in enumerate(data.get("diff") or [], 1):
        out.append({
            "code": str(item.get("f12") or "").zfill(5),
            "market": "HK",
            "rank": i,
            "name": item.get("f14"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "涨幅榜（热度代理，延时行情）" if delayed else "涨幅榜（热度代理）",
        })
    return out


# ============================================================
# 1b. 全量个股列表（stock_master 同步源）
# ============================================================

# 各市场全量清单的 fs 过滤条件（2026-12-08 实测总量：A 5935 / HK 2932 / US 13890）
STOCK_LIST_FS = {
    # 深主板 + 创业板 + 沪主板 + 科创板 + 北交所
    "A": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
    "HK": "m:116+t:3,m:116+t:4",
    "US": "m:105,m:106,m:107",
}

# f12=代码 f13=市场号 f14=名称 f26=上市日期(YYYYMMDD) f100=行业 f2=最新价
STOCK_LIST_FIELDS = "f12,f13,f14,f26,f100,f2"


def _norm_list_date(raw: Any) -> Optional[str]:
    """东财上市日期是 `20221018` 这样的整数；取不到（0/None/"-"）返回 None，不猜。"""
    try:
        s = str(int(raw))
    except (TypeError, ValueError):
        return None
    if len(s) != 8:
        return None
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"


@source_gate("eastmoney", [])
def fetch_stock_list(market: str = "A", page: int = 1,
                     page_size: int = 100) -> Tuple[List[dict], int]:
    """全市场个股清单（分页）。返回 `(rows, total)`。

    **按代码升序（fid=f12&po=0）分页**：按价格/涨幅排序会随行情变动导致翻页错位丢股，
    代码是唯一稳定键。

    注意实测 `pz` 上限是 **100**（传 500/1000 依然只回 100 条），所以调用方要自己翻页。
    """
    fs = STOCK_LIST_FS.get((market or "").upper())
    if not fs:
        return [], 0
    query = (f"?pn={page}&pz={page_size}&po=0&np=1&fltt=2&invt=2&fid=f12"
             f"&fs={fs}&fields={STOCK_LIST_FIELDS}")
    data, _delayed = _fetch_clist(query)
    if not data:
        return [], 0
    total = int(data.get("total") or 0)

    rows: List[dict] = []
    for item in data.get("diff") or []:
        code = str(item.get("f12") or "").strip()
        if not code:
            continue
        f13 = item.get("f13")
        if f13 == 116:
            mkt = "HK"
        elif f13 == 1:
            mkt = "SH"
        elif f13 in (105, 106, 107):
            mkt = "US"
        elif f13 == 0:
            # 深市与北交所同为 0. 前缀，靠代码段区分（43/83/87/88/92 → BJ）
            from services.providers.tencent import infer_a_market
            mkt = infer_a_market(code)
        else:
            mkt = ""
        if not mkt:
            continue
        rows.append({
            "code": code.zfill(5) if mkt == "HK" else code,
            "market": mkt,
            "name": (item.get("f14") or "").strip(),
            "industry": (item.get("f100") or "").strip() or None,
            "list_date": _norm_list_date(item.get("f26")),
            # f2 为 "-" = 当前无报价。东财 clist **包含已退市标的**
            # （实测 A 股每页约 20 条，如 `PT金田A` / `国华退` / `ST星源`），
            # 所以"出现在清单里"不等于"在市"，必须靠报价区分，交给调用方定 status。
            "has_quote": item.get("f2") not in (None, "-", ""),
        })
    return rows, total


# ============================================================
# 2. 指数（ulist.np 批量）
# ============================================================

@source_gate("eastmoney", [])
def fetch_index_batch(secmap: Dict[str, str]) -> List[Dict]:
    """用东财 ulist.np 批量拉指数，返回统一格式。

    注意：fields 必须含 f13，否则响应里 f13=null，secid 拼不出来。
    匹配时同时用 secid 与 f12 代码，避免单点失败。
    东财对停牌/无数据返回 "-"，一律过滤（不估算）。
    """
    if not secmap:
        return []
    secids = ",".join(secmap.keys())
    url = (
        "https://push2.eastmoney.com/api/qt/ulist.np/get"
        f"?fltt=2&secids={secids}"
        "&fields=f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18,f124"
    )
    # retries=1：指数卡片有 index_daily 兜底（P0-5），丢一次由下次刷新补；
    # 而对一个正在限流的对端重试三次，正是把自己的封禁时间拉长的行为（P2-2）
    data = http.get(url, headers=EM_HEADERS, retries=1,
                    timeout=C.INDEX_HTTP_TIMEOUT)
    rows: List[Dict] = []
    if not isinstance(data, dict):
        return rows
    code_name = {k.split(".")[-1]: v for k, v in secmap.items()}
    for item in ((data.get("data") or {}).get("diff")) or []:
        f12, f13 = item.get("f12"), item.get("f13")
        secid = f"{f13}.{f12}" if f13 is not None else ""
        name = secmap.get(secid) or code_name.get(f12 or "") or item.get("f14") or ""
        if not name:
            continue
        price = to_float(item.get("f2"))
        pct = to_float(item.get("f3"))
        if price is None or pct is None:
            continue
        rows.append({
            "name": name,
            "price": price,
            "change_pct": pct,
            "change": to_float(item.get("f4")),
            "volume_wan": to_float(item.get("f5")),
            "amount_yi": to_float(item.get("f6")),
            # PRD §5.1.2 卡片字段：今开 / 昨收 / 最高 / 最低（东财对部分指数返回 "-"，一律置 None 不估算）
            "open": to_float(item.get("f17")),
            "prev_close": to_float(item.get("f18")),
            "high": to_float(item.get("f15")),
            "low": to_float(item.get("f16")),
            # f124 = 该指数行情时间（Unix 秒，绝对时间，无时区歧义）；取不到为 None
            "quote_ts": to_float(item.get("f124")),
            "code": f12,
            "source": C.SRC_EASTMONEY,
        })
    return rows


@source_gate("eastmoney", {})
def fetch_breadth(secmap: Dict[str, str]) -> Dict[str, Any]:
    """市场广度（涨跌家数）。取第一个有 f104 的指数。"""
    if not secmap:
        return {}
    secids = ",".join(secmap.keys())
    data = http.get(
        "https://push2.eastmoney.com/api/qt/ulist.np/get"
        f"?fltt=2&secids={secids}&fields=f12,f14,f104,f105,f106",
        headers=EM_HEADERS,
        retries=1,          # 涨跌家数缺了只是少一块展示，不值得为它重试（P2-2）
        timeout=C.INDEX_HTTP_TIMEOUT,
    )
    if not isinstance(data, dict):
        return {}
    for item in ((data.get("data") or {}).get("diff")) or []:
        if item.get("f104") is not None:
            return {
                "up": item.get("f104"), "down": item.get("f105"),
                "flat": item.get("f106"), "source": C.SRC_EASTMONEY,
            }
    return {}


# ============================================================
# 3. 个股详情（港股 PB 补齐 / 市值）
# ============================================================

def _detail_get(secid: str, fields: str) -> Dict[str, Any]:
    """个股详情 stock/get，按 DETAIL_HOSTS 降级。返回 data 节点（失败 {}）。

    只用于**日级/静态字段**（52 周高低、PB、市值）。现价请走腾讯实时快照——
    延时域名上的 f43 落后约 15 分钟，混进实时表格就是假数。
    """
    for host in DETAIL_HOSTS:
        url = (f"https://{host}/api/qt/stock/get"
               f"?secid={secid}&fltt=2&fields={fields}")
        data = http.get(url, headers=EM_HEADERS)
        if isinstance(data, dict) and (data.get("data") or {}):
            return data["data"]
    return {}


@source_gate("eastmoney", {})
def fetch_stock_detail(market: str, code: str) -> Dict[str, Any]:
    """东财个股详情。f167=PB f162=PE(动) f173=ROE f116=总市值 f117=流通市值

    用途：腾讯港股行情缺 PB 时的补齐源（实测 f167 与腾讯 f[58] 一致）。
    """
    d = _detail_get(em_secid(market, code), "f43,f57,f58,f162,f167,f173,f116,f117")
    if not d:
        return {}
    return {
        "code": d.get("f57"),
        "name": d.get("f58"),
        "price": to_float(d.get("f43")),
        "pe": to_float(d.get("f162")),
        "pb": to_float(d.get("f167")),
        "roe": to_float(d.get("f173")),
        "mcap_total": to_float(d.get("f116")),
        "mcap_float": to_float(d.get("f117")),
        "source": C.SRC_EASTMONEY,
        "source_detail": "个股详情",
    }


# ============================================================
# 3b. 52 周高低（自选池「位置」列的权威源）
# ============================================================

# 美股 secid 前缀按交易所分（2026-12-09 实测）：
#   .OQ → 105（纳斯达克，AAPL/MSFT）  .N → 106（纽交所，BABA/TSM/GE）
#   .A / .P → 107（美交所）
# 腾讯快照的美股 code 自带交易所后缀（`AAPL.OQ`），东财 secid 要**剥掉后缀**再配前缀。
_US_EXCHANGE_PREFIX = {"OQ": "105", "N": "106", "A": "107", "P": "107"}


def _us_secid(code: str) -> List[str]:
    """美股 secid 候选（按后缀定位交易所；无后缀时给三所候选让调用方试）。

    2026-12-10 实测两个坑：
    1. **`BRK.B` 的点号是股票类别不是交易所**。原来见点就 rsplit，把 BRK.B 切成
       base='BRK' + ex='B'，'B' 不在映射里 → 退化成三所试 `105.BRK`，
       而 BRK（A 类股）是另一只股票，价格差 1000 倍。现只对已知交易所后缀剥离。
    2. **东财用下划线表示类别股**：`106.BRK_B` 有数据（3949 根），
       `106.BRK.B` 返回 rc=100 空。所以剥不掉后缀时把 `.` 换成 `_` 再试。
    """
    c = (code or "").strip().upper()
    if "." in c:
        base, ex = c.rsplit(".", 1)
        p = _US_EXCHANGE_PREFIX.get(ex)
        if p:
            return [f"{p}.{base}"]
        # 不是交易所后缀 → 类别股（BRK.B）：东财用下划线
        under = c.replace(".", "_")
        return [f"106.{under}", f"105.{under}", f"107.{under}",
                f"105.{c}", f"106.{c}", f"107.{c}"]
    return [f"105.{c}", f"106.{c}", f"107.{c}"]


@source_gate("eastmoney", {})
def fetch_week52(market: str, code: str) -> Dict[str, Any]:
    """52 周最高/最低（**前复权口径，与现价可比**）。

    为什么必须单独取（2026-12-09 实测定位的口径 bug）：
    - 腾讯快照只有港股/美股带 52 周高低（f[48]/f[49]），**A 股那两个位置是涨跌停价**，
      取过来就是脏数据（P0-5 已修，A 股一律 None）。
    - 库内 klines 是**后复权**（茅台高点 10430），拿它当「52 周高」和现价 1524 并排显示，
      用户看到的是两个不可比的数；用 k=hfq末根/昨收 换算也不准（除权因子分段变化，
      实测低点误差 12.5%）。
    - 东财 f174/f175 是**前复权 250 交易日**口径：实测与腾讯 qfq K 线 250 根
      max(high)/min(low) 逐值吻合（茅台 1539.976/1151.01、格力 41.4/34.27、
      腾讯控股 633.7/333.0），且与现价同口径 → 可直接算 52 周位置。

    返回 {high, low, source}；取不到返回 {}（**不估算、不拿 hfq 顶替**）。
    """
    m = (market or "").upper()
    secids = _us_secid(code) if m == "US" else [em_secid(m, code)]
    for secid in secids:
        d = _detail_get(secid, "f57,f174,f175")
        hi, lo = to_float(d.get("f174")), to_float(d.get("f175"))
        # 合理性过滤：东财对无数据回 "-"（to_float→None）；0/负值/高<低 一律视为缺口
        if hi is None or lo is None or hi <= 0 or lo <= 0 or hi < lo:
            continue
        return {"high": hi, "low": lo, "source": C.SRC_EASTMONEY}
    return {}


# ============================================================
# 3c. 美股 K 线（PRD §6.3.3 / Q10：**腾讯 us 通道已退化，东财为唯一可用源**）
# ============================================================

# 2026-12-10 实测结论：
#   腾讯 us 的 fqkline / usfqkline / newfqkline / kline 四个通道**都只回 2 根**
#   （2011-06-02 + 当日），且 qfq/hfq 请求一律落到 `day`。同参数下 hk00700 回 300 根、
#   sh600519 回 301 根 —— 证明不是参数写错，是腾讯美股历史通道退化。
#   东财 push2his 可用：AAPL 10648 根全历史，日/周/月齐全，fqt=0/1/2 三口径齐全，
#   末根 OHLC 与腾讯快照逐值吻合（353.560/352.270/353.850/348.140）。
#
# **参数关键**：必须 `beg=0&end=20500101`（开区间）。用具体日期区间
# （beg=20250101&end=20261210）会被服务端直接断连（RemoteDisconnected）。
_US_KLINE_HOSTS = (
    "http://push2his.eastmoney.com",
    "https://push2his.eastmoney.com",
)
# fqt: 0=不复权 1=前复权 2=后复权（与腾讯 fq 语义对齐）
_US_FQT = {"": 0, "qfq": 1, "hfq": 2}
_US_KLT = {"day": 101, "week": 102, "month": 103}


def _us_kline_raw(secid: str, fqt: int, klt: int, lmt: int) -> Optional[dict]:
    """拉美股 K 线原始 data 节点。全部 host 失败返回 None。"""
    q = (f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
         "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
         f"&klt={klt}&fqt={fqt}&beg=0&end=20500101&lmt={lmt}")
    for host in _US_KLINE_HOSTS:
        data = http.get(f"{host}/api/qt/stock/kline/get{q}")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (ValueError, TypeError):
                continue
        if isinstance(data, dict) and data.get("data"):
            return data["data"]
    return None


def _parse_us_klines(klines: List[str]) -> List[dict]:
    """东财 klines 是逗号串：日期,开,收,高,低,量,额,振幅,涨跌幅,涨跌额,换手。

    **注意顺序是 开,收,高,低**（不是 OHLC），与腾讯一致但容易看错。
    """
    out: List[dict] = []
    for line in klines or []:
        p = str(line).split(",")
        if len(p) < 6:
            continue
        try:
            out.append({
                "date": p[0],
                "open": float(p[1]),
                "close": float(p[2]),
                "high": float(p[3]),
                "low": float(p[4]),
                "volume": float(p[5]),
            })
        except (ValueError, TypeError):
            continue
    return out


@source_gate("eastmoney", [])
def fetch_index_daily_klines(secid: str, days: int = 120) -> List[dict]:
    """指数日线（复权口径 fqt=0，指数无复权概念）。

    与美股个股走的是**同一个 push2his 接口**（`_us_kline_raw` 只是历史命名），
    实测 `1.000001`（上证）/`100.HSI`（恒生）/`100.N225`（日经）都能返回完整历史。
    用途：一次性回补 `index_daily`，让休市/盘前能取到「前 1 交易日开收」。
    取不到返回 []，**不编造**。
    """
    data = _us_kline_raw(secid, fqt=0, klt=101, lmt=max(int(days), 1))
    if not data:
        return []
    return _parse_us_klines(data.get("klines") or [])[-int(days):]


@source_gate("eastmoney", {"rows": [], "fq": ""})
def fetch_us_kline_ex(code: str, days: int = C.KLINE_DAYS, fq: str = "qfq",
                      period: str = "day") -> Dict[str, Any]:
    """美股 K 线 + **实际生效的复权口径**。返回 `{"rows": [...], "fq": ..., "source": ...}`。

    与 `tencent.fetch_kline_ex` 同契约，方便上层统一消费。
    `fq` 返回实际口径：东财 fqt 请求什么就给什么，但仍按"实际拿到的"标注，
    不写死请求值 —— 保持与 A/港股一致的防口径污染约定。

    period: day / week / month（前端 K 线四面板的日/周/月切换）。
    取不到返回 `{"rows": [], "fq": ""}`，**不拿 2 根残数据冒充完整历史**。
    """
    fqt = _US_FQT.get(fq, 0)
    klt = _US_KLT.get(period, 101)
    for secid in _us_secid(code):
        d = _us_kline_raw(secid, fqt, klt, max(1, int(days)))
        if not d:
            continue
        rows = _parse_us_klines(d.get("klines") or [])
        if not rows:
            continue
        return {"rows": rows, "fq": fq if fqt else "",
                "source": C.SRC_EASTMONEY, "secid": secid,
                "name": d.get("name")}
    return {"rows": [], "fq": ""}


# ============================================================
# 4. 财务（F10）
# ============================================================

@source_gate("eastmoney", {})
def fetch_fundamentals(market: str, code: str) -> Dict[str, Any]:
    """主要财务指标（最近报告期）。数据缺失返回 None，不填充。"""
    secucode = em_secucode(market, code)
    url = (
        "https://datacenter.eastmoney.com/securities/api/data/v1/get"
        "?reportName=RPT_F10_FINANCE_MAINFINADATA&columns=ALL"
        f"&filter=(SECUCODE%3D%22{secucode}%22)"
        "&pageNumber=1&pageSize=2&sortColumns=REPORT_DATE&sortTypes=-1"
        "&source=HSF10&client=PC"
    )
    data = http.get(url, headers={"User-Agent": C.USER_AGENT})
    if not isinstance(data, dict):
        return {}
    rows = ((data.get("result") or {}).get("data")) or []
    if not rows:
        return {}
    r = rows[0]

    def _num(key):
        return to_float(r.get(key))

    return {
        "report_date": (r.get("REPORT_DATE") or "")[:10],
        "report_type": r.get("REPORT_TYPE"),
        "roe": _num("ROEJQ"),                        # ROE 加权 %
        "gross_margin": _num("XSMLL"),               # 销售毛利率 %
        "net_margin": _num("XSJLL"),                 # 销售净利率 %
        "debt_ratio": _num("ZCFZL"),                 # 资产负债率 %
        "revenue_yoy": _num("TOTALOPERATEREVETZ"),   # 营收同比 %
        "profit_yoy": _num("PARENTNETPROFITTZ"),     # 归母净利同比 %
        "cf_to_revenue": _num("JYXJLYYSR"),          # 经营现金流/营收
        "eps": _num("EPSJB"),
        "bps": _num("BPS"),
        "source": C.SRC_EASTMONEY,
        "source_detail": "F10 主要财务指标",
    }


# ============================================================
# 5. 消息面（7x24 快讯）
# ============================================================

@source_gate("eastmoney", [])
def fetch_news(hours_back: int = 48, page_size: int = 100) -> List[dict]:
    """东财 7x24 快讯，按时间窗过滤。返回 [{time, title, summary, url, source, region}]"""
    url = (
        "https://np-listapi.eastmoney.com/comm/web/getNewsByColumns"
        "?client=web&biz=web_724&column=350&order=1&needInteractData=0"
        f"&page_index=1&page_size={page_size}&req_trace={int(time.time())}"
    )
    data = http.get(url, headers={"User-Agent": C.USER_AGENT})
    if not isinstance(data, dict):
        return []
    items = ((data.get("data") or {}).get("list")) or []
    cutoff = C.now_bj() - timedelta(hours=hours_back)
    out: List[dict] = []
    for it in items:
        show = it.get("showTime") or ""
        try:
            dt = datetime.strptime(show, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if dt < cutoff:
            continue
        out.append({
            "time": show,
            "title": (it.get("title") or it.get("summary") or "")[:200],
            "summary": (it.get("summary") or "")[:400],
            "url": it.get("uniqueUrl") or "",
            "source": C.SRC_EM_NEWS,
            "region": "domestic",
            "fetched_at": now_iso(),
        })
    return out
