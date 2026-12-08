"""东方财富：人气榜 / 港股榜 / F10 财务 / 7x24 快讯 / 指数

⚠️ **东财 push2 是 IP 级限流**（PRD §11.2.3 坑 10，2026-12-07 三次实测触发）：
    连续高频请求后整个 `push2.eastmoney.com` 会返回 `RemoteDisconnected`
    （0.1s 内快速断开，非超时），`clist` / `ulist.np` 一起失效，约 25-30 分钟自愈。
    所以本模块所有请求都走 `base.http`（带 host 级熔断），并且**所有对外函数
    都必须由调用方准备降级源**（腾讯限流宽松，实测 0.2s 返回）。

接口：
- `emappdata.eastmoney.com`      人气榜（POST）
- `push2.eastmoney.com`          榜单 clist / 指数 ulist.np / 个股详情 stock/get
- `datacenter.eastmoney.com`     F10 主要财务指标
- `np-listapi.eastmoney.com`     7x24 快讯
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List

import config as C
from services.providers.base import http, now_iso, to_float

log = logging.getLogger("providers.eastmoney")

EM_HEADERS = {"User-Agent": C.USER_AGENT, "Referer": "https://quote.eastmoney.com/"}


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


def fetch_hk_by_amount(page_size: int = 100) -> List[dict]:
    """港股热点代理：成交额榜（人气榜接口不覆盖港股，如实标注代理口径）"""
    url = (
        "https://push2.eastmoney.com/api/qt/clist/get"
        f"?pn=1&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f6"
        "&fs=m:116+t:3,m:116+t:4&fields=f2,f3,f5,f6,f12,f14"
    )
    data = http.get(url)
    out: List[dict] = []
    if not data or not (data.get("data") or {}).get("diff"):
        return out
    for i, item in enumerate(data["data"]["diff"], 1):
        out.append({
            "code": str(item.get("f12") or "").zfill(5),
            "market": "HK",
            "rank": i,
            "name": item.get("f14"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "成交额榜（热度代理）",
            "amount": item.get("f6"),
        })
    return out


def fetch_hk_by_change(page_size: int = 50) -> List[dict]:
    """港股热点代理补充：涨幅榜"""
    url = (
        "https://push2.eastmoney.com/api/qt/clist/get"
        f"?pn=1&pz={page_size}&po=1&np=1&fltt=2&invt=2&fid=f3"
        "&fs=m:116+t:3,m:116+t:4&fields=f2,f3,f6,f12,f14"
    )
    data = http.get(url)
    out: List[dict] = []
    if not data or not (data.get("data") or {}).get("diff"):
        return out
    for i, item in enumerate(data["data"]["diff"], 1):
        out.append({
            "code": str(item.get("f12") or "").zfill(5),
            "market": "HK",
            "rank": i,
            "name": item.get("f14"),
            "source": C.SRC_EASTMONEY,
            "source_detail": "涨幅榜（热度代理）",
        })
    return out


# ============================================================
# 2. 指数（ulist.np 批量）
# ============================================================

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
        f"?fltt=2&secids={secids}&fields=f2,f3,f4,f5,f6,f12,f13,f14"
    )
    data = http.get(url, headers=EM_HEADERS)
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
            "code": f12,
            "source": C.SRC_EASTMONEY,
        })
    return rows


def fetch_breadth(secmap: Dict[str, str]) -> Dict[str, Any]:
    """市场广度（涨跌家数）。取第一个有 f104 的指数。"""
    if not secmap:
        return {}
    secids = ",".join(secmap.keys())
    data = http.get(
        "https://push2.eastmoney.com/api/qt/ulist.np/get"
        f"?fltt=2&secids={secids}&fields=f12,f14,f104,f105,f106",
        headers=EM_HEADERS,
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

def fetch_stock_detail(market: str, code: str) -> Dict[str, Any]:
    """东财个股详情。f167=PB f162=PE(动) f173=ROE f116=总市值 f117=流通市值

    用途：腾讯港股行情缺 PB 时的补齐源（实测 f167 与腾讯 f[58] 一致）。
    """
    url = (
        "https://push2.eastmoney.com/api/qt/stock/get"
        f"?secid={em_secid(market, code)}&fltt=2"
        "&fields=f43,f57,f58,f162,f167,f173,f116,f117"
    )
    data = http.get(url, headers=EM_HEADERS)
    if not isinstance(data, dict):
        return {}
    d = data.get("data") or {}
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
# 4. 财务（F10）
# ============================================================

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
    cutoff = datetime.now() - timedelta(hours=hours_back)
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
