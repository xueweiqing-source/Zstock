"""指数栏服务（首页三栏之一，PRD §5.1）

职责：把 provider 的指数快照 + `services.session` 的交易时段状态机，
合成前端卡片所需的完整字段（PRD §5.1.2），对外只暴露 `index_cards()`。

数据流：
    providers.fetch_market_overview()   —— TTL 3s/30s 自适应 + singleflight + 东财→腾讯降级
    services.session.market_session()   —— 按市场本地时区判断 TRADING/CLOSED/HOLIDAY
                    ↓
    index_cards(regions) -> {items:[卡片...], turnover, breadth, refresh_interval, ...}

诚实口径：
- 指数口径下 `open/prev_close/high/low` 取不到时一律 `None`，**不估算**
  （东财对部分海外指数返回 "-"，腾讯兜底品种也可能缺今开）；
- `quote_time_*` 是**本次快照的抓取时点**（不是交易所撮合时间），
  字段名带 `_source: "fetch"` 明示，避免被误读成实时 tick；
- 节假日日历查不到时 `calendar_verified=false`，前端必须提示"节假日未校验"。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

import config as C
from services import providers as S
from services import session as SS

log = logging.getLogger("services.indices")

# 区域分组：键与 pool.MARKET_SECS 分组名对齐，顺序即前端展示顺序
REGIONS: Dict[str, str] = {
    "a_shares": "A股",
    "hk": "港股",
    "us": "美股",
    "asia": "亚太",
    "europe": "欧洲",
}

# 区域别名（前端可能传 a / cn / global）
_REGION_ALIASES = {
    "A": "a_shares", "CN": "a_shares", "A_SHARES": "a_shares", "ASHARES": "a_shares",
    "HK": "hk", "US": "us", "ASIA": "asia", "EUROPE": "europe",
}

# 指数名 → 交易时段状态机的市场键。
# 必须逐个指名：亚太/欧洲分组里混着 KR/JP/SG/IN/UK/DE/FR 七个不同时区，
# 用"区域"一刀切会把日经当成韩国时间。
INDEX_MARKET: Dict[str, str] = {
    # A股
    "上证指数": "A", "深证成指": "A", "创业板指": "A", "科创50": "A", "沪深300": "A",
    # 港股
    "恒生指数": "HK", "恒生科技": "HK", "恒生科技指数": "HK", "国企指数": "HK",
    # 美股
    "道琼斯": "US", "标普500": "US", "纳斯达克": "US", "纳斯达克100": "US",
    # 亚太
    "日经225": "JP", "韩国KOSPI": "KR", "新加坡海峡": "SG", "印度SENSEX": "IN",
    # 欧洲
    "英国富时100": "UK", "德国DAX": "DE", "法国CAC40": "FR",
}

# 主状态/细分阶段 → 卡片角标文案（PRD §5.1.2：交易中 / 已收盘 / 休市）
STATUS_LABEL = {
    "TRADING": "交易中",
    "CLOSED": "已收盘",
    "HOLIDAY": "休市",
}
PHASE_LABEL = {
    "PRE_OPEN": "未开盘",
    "MORNING": "早盘",
    "BREAK": "午间休市",
    "AFTERNOON": "午盘",
    "AFTER_CLOSE": "已收盘",
    "WEEKEND": "休市",
    "HOLIDAY": "休市",
}


def _norm_regions(regions: Optional[Iterable[str]]) -> List[str]:
    """归一化区域参数；空/全部非法 → 全区域"""
    if not regions:
        return list(REGIONS)
    out: List[str] = []
    for raw in regions:
        k = (raw or "").strip()
        if not k:
            continue
        k = _REGION_ALIASES.get(k.upper(), k.lower())
        if k in REGIONS and k not in out:
            out.append(k)
    return out or list(REGIONS)


def _localize(fetched_at: str, tz_name: str) -> str:
    """把抓取时点（北京时间 naive 字符串）换算成目标市场本地时间。

    解析失败时原样返回，绝不编造时间。
    """
    try:
        naive = datetime.strptime(fetched_at, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return fetched_at
    try:
        return naive.replace(tzinfo=ZoneInfo(SS.BJ_TZ)).astimezone(
            ZoneInfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception as e:  # noqa: BLE001  缺 tzdata 时降级为北京时间
        log.debug("时区换算失败 %s -> %s: %s", fetched_at, tz_name, e)
        return fetched_at


_TC_TIME_FORMATS = ("%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S")


def _quote_times(row: Dict[str, Any], tz_name: str, fetched_at: str) -> tuple:
    """行情时间三元组 (本地时间, 北京时间, 来源)。

    优先级：东财 f124（Unix 秒，绝对时间）> 腾讯 f[30]（市场本地时间）> 抓取时点。
    前两者是**交易所给的行情时间**，第三者是"快照抓取时点"——必须由 `quote_time_source`
    区分开，否则休市时的旧收盘价会被误读成"刚刚更新的现价"。
    """
    ts = row.get("quote_ts")
    if isinstance(ts, (int, float)) and ts > 0:
        try:
            dt = datetime.fromtimestamp(float(ts), tz=ZoneInfo("UTC"))
            return (dt.astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S"),
                    dt.astimezone(ZoneInfo(SS.BJ_TZ)).strftime("%Y-%m-%d %H:%M:%S"),
                    "quote")
        except Exception as e:  # noqa: BLE001
            log.debug("f124 时间换算失败 %s: %s", ts, e)

    raw = str(row.get("quote_time_raw") or "").strip()
    if raw:
        for fmt in _TC_TIME_FORMATS:
            try:
                naive = datetime.strptime(raw, fmt)
            except ValueError:
                continue
            try:
                aware = naive.replace(tzinfo=ZoneInfo(tz_name))   # 腾讯给的是市场本地时间
                return (aware.strftime("%Y-%m-%d %H:%M:%S"),
                        aware.astimezone(ZoneInfo(SS.BJ_TZ)).strftime("%Y-%m-%d %H:%M:%S"),
                        "quote")
            except Exception:  # noqa: BLE001
                break

    return _localize(fetched_at, tz_name), fetched_at, "fetch"


def _sessions_cache(now: Optional[datetime] = None) -> Dict[str, Dict[str, Any]]:
    """一次性取全部市场的状态快照（避免逐指数重复算日历）"""
    out: Dict[str, Dict[str, Any]] = {}
    for key in set(INDEX_MARKET.values()):
        try:
            out[key] = SS.market_session(key, now)
        except Exception as e:  # noqa: BLE001  单市场失败不能拖垮整栏
            log.warning("市场状态获取失败 %s: %s", key, e)
    return out


def _card(row: Dict[str, Any], region: str, sessions: Dict[str, Dict[str, Any]],
          fetched_at: str) -> Dict[str, Any]:
    """单张指数卡片。取不到的字段一律 None，不做任何推算。"""
    name = row.get("name") or ""
    market = INDEX_MARKET.get(name)
    sess = sessions.get(market or "") or {}
    tz_name = SS.MARKETS[market].tz if market in SS.MARKETS else SS.BJ_TZ

    amount = row.get("amount_yi")  # 东财 f6 单位是元（历史命名），此处保持原值
    if not amount:                 # 海外指数东财常回 0，0 是"未提供"不是"零成交"
        amount = None
    qt_local, qt_bj, qt_src = _quote_times(row, tz_name, fetched_at)

    # 极小涨跌的百分比会被数据源四舍五入成 0.0（如上证 -0.01 点 / 3639.59 = -0.0003%），
    # 但涨跌额仍带符号。前端按 change_pct 着色，pct=0 就会把"微跌"画成红色——
    # 方向必须由 change 兜底，pct 归零时补最小精度。
    change, pct = row.get("change"), row.get("change_pct")
    if (isinstance(change, (int, float)) and isinstance(pct, (int, float))
            and pct == 0 and change != 0):
        pct = 0.01 if change > 0 else -0.01

    return {
        "region": region,
        "region_label": REGIONS[region],
        "name": name,
        "code": row.get("code"),
        "market": market,                       # A/HK/US/JP/KR/SG/IN/UK/DE/FR；认不出为 None
        "market_label": SS.MARKETS[market].label if market in SS.MARKETS else None,
        "status": sess.get("status") or "UNKNOWN",
        "phase": sess.get("phase") or "UNKNOWN",
        "status_label": STATUS_LABEL.get(sess.get("status") or "", "—"),
        "phase_label": PHASE_LABEL.get(sess.get("phase") or "", "—"),
        "is_trading": bool(sess.get("is_trading")),
        "calendar_verified": sess.get("calendar_verified"),
        "price": row.get("price"),
        "open": row.get("open"),
        "prev_close": row.get("prev_close"),
        "high": row.get("high"),
        "low": row.get("low"),
        "change": row.get("change"),
        "change_pct": pct,
        "amount": amount,
        "amount_yi": round(amount / 1e8, 1) if isinstance(amount, (int, float)) else None,
        "quote_time_local": qt_local,
        "quote_time_bj": qt_bj,
        "quote_time_source": qt_src,            # quote=交易所行情时间 / fetch=快照抓取时点
        "source": row.get("source"),
    }


def index_cards(regions: Optional[Iterable[str]] = None,
                now: Optional[datetime] = None) -> Dict[str, Any]:
    """首页指数栏数据（PRD §5.1.4）。

    返回:
        {
          fetched_at, is_stale, ttl, regions: [键...],
          items: [卡片...],                     # 已按区域顺序平铺
          groups: [{region, label, items:[...]}],
          turnover: {total_yi, sh_yi, sz_yi},   # A 股两市成交额（可选）
          breadth: {up, down, flat},
          any_trading: bool,
          refresh_interval: int,                # 秒；0 = 休市不自动刷新
          calendar_verified: bool,              # 全区域日历是否已验证
        }
    """
    wanted = _norm_regions(regions)
    ov = S.fetch_market_overview()             # 自带 TTL + singleflight + 降级
    fetched_at = ov.get("fetched_at") or ""
    is_stale = bool(ov.get("is_stale"))
    sessions = _sessions_cache(now)

    raw: Dict[str, List[Dict[str, Any]]] = {
        "a_shares": (ov.get("a_shares") or {}).get("indices") or [],
        "hk": (ov.get("hk") or {}).get("indices") or [],
        "us": (ov.get("global") or {}).get("us") or [],
        "asia": (ov.get("global") or {}).get("asia") or [],
        "europe": (ov.get("global") or {}).get("europe") or [],
    }

    groups: List[Dict[str, Any]] = []
    items: List[Dict[str, Any]] = []
    verified_flags: List[bool] = []
    any_trading = False
    for region in wanted:
        rows = [_card(r, region, sessions, fetched_at) for r in raw.get(region, [])]
        for it in rows:
            items.append(it)
            if it["is_trading"]:
                any_trading = True
            if it["calendar_verified"] is not None:
                verified_flags.append(bool(it["calendar_verified"]))
        groups.append({"region": region, "label": REGIONS[region], "items": rows})

    return {
        "fetched_at": fetched_at,
        "is_stale": is_stale,
        "ttl": ov.get("ttl"),
        "regions": wanted,
        "items": items,
        "groups": groups,
        "turnover": (ov.get("a_shares") or {}).get("turnover") or {},
        "breadth": (ov.get("a_shares") or {}).get("breadth") or {},
        "any_trading": any_trading,
        # PRD §5.1.1 / §9.2：交易时段按系统配置间隔自动刷新（默认 10s）；
        # 全休市不自动刷新（前端显示"最后更新"）
        "refresh_interval": int(C.load_system_config()["index_refresh_sec"]) if any_trading else 0,
        "calendar_verified": all(verified_flags) if verified_flags else False,
    }
