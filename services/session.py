"""市场交易时段状态机（PRD §5.1.3）

为什么需要：跨时区市场必须按**市场本地时区**判断状态，不能用服务器时间一刀切。
首页/自选池的 5s 刷新、行情缓存 TTL、预测栏"最后更新"提示都依赖它。

对外接口：
    market_session("A")      -> 单市场状态快照
    any_trading(["A","HK"])  -> 任一市场是否交易中（自选跨市场时决定是否高频）
    quote_ttl(["A","HK"])    -> 按状态给缓存 TTL（交易中 3s / 休市 30s）
    sessions_snapshot(...)   -> 给 API 用的批量快照

状态口径（与 PRD 一致）：
    status : TRADING | CLOSED | HOLIDAY      —— 对外主状态
    phase  : PRE_OPEN | MORNING | BREAK | AFTERNOON | AFTER_CLOSE | WEEKEND | HOLIDAY
             —— 细分阶段，前端可用来显示"午间休市""已收盘"等文案

节假日：查 `market_calendar` 表。**查不到记录时按"工作日=开市"降级**，
并置 `calendar_verified=False`（前端需标注"节假日未校验"）——绝不假装已校验。
DB 不可用（未设 DB_HOST / 连接失败）时同样降级，状态机不能因为查不到日历而整体失效。

时区：依赖 `zoneinfo` + `tzdata`。Windows 上 Python 不自带 IANA 时区库，
**必须 `pip install tzdata`**（已写入 requirements.txt），否则 ZoneInfoNotFoundError。
"""
from __future__ import annotations

import logging
import threading
import time as _time
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # zoneinfo 在缺 tzdata 时抛 ZoneInfoNotFoundError，这里延迟到实际取用
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None  # type: ignore

import config as C

log = logging.getLogger("services.session")

BJ_TZ = "Asia/Shanghai"


# ============================================================
# 市场定义（交易时段均为**市场本地时间**）
# ============================================================

class MarketDef:
    __slots__ = ("key", "label", "tz", "sessions", "note")

    def __init__(self, key: str, label: str, tz: str,
                 sessions: Sequence[Tuple[str, str]], note: str = ""):
        self.key = key
        self.label = label
        self.tz = tz
        # [(start, end)]，按时间升序；end 为开区间上界（end 时刻整点即已休市）
        self.sessions: List[Tuple[time, time]] = [
            (_hhmm(s), _hhmm(e)) for s, e in sessions
        ]
        self.note = note


def _hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


MARKETS: Dict[str, MarketDef] = {
    "A": MarketDef("A", "A股", "Asia/Shanghai",
                   [("09:30", "11:30"), ("13:00", "15:00")]),
    "HK": MarketDef("HK", "港股", "Asia/Hong_Kong",
                    [("09:30", "12:00"), ("13:00", "16:00")]),
    "US": MarketDef("US", "美股", "America/New_York",
                    [("09:30", "16:00")]),
    "KR": MarketDef("KR", "韩国", "Asia/Seoul",
                    [("09:00", "15:30")]),
    "JP": MarketDef("JP", "日本", "Asia/Tokyo",
                    [("09:00", "11:30"), ("12:30", "15:30")]),
    "SG": MarketDef("SG", "新加坡", "Asia/Singapore",
                    [("09:00", "12:00"), ("13:00", "17:00")]),
    "IN": MarketDef("IN", "印度", "Asia/Kolkata",
                    [("09:15", "15:30")]),
    "UK": MarketDef("UK", "英国", "Europe/London",
                    [("08:00", "16:30")]),
    "DE": MarketDef("DE", "德国", "Europe/Berlin",
                    [("09:00", "17:30")]),
    "FR": MarketDef("FR", "法国", "Europe/Paris",
                    [("09:00", "17:30")]),
}

# 别名：数据源/前端可能用 SH/SZ/a_shares/europe 等写法
_ALIASES = {
    "SH": "A", "SZ": "A", "BJ": "A", "CN": "A", "A": "A",
    "A_SHARES": "A", "ASHARE": "A", "ASHARES": "A",
    "HK": "HK", "HKEX": "HK",
    "US": "US", "USA": "US",
    "KR": "KR", "KS": "KR", "KOSPI": "KR",
    "JP": "JP", "T": "JP",
    "SG": "SG", "IN": "IN",
    "UK": "UK", "GB": "UK", "FTSE": "UK",
    "DE": "DE", "DAX": "DE",
    "FR": "FR", "CAC": "FR",
}

# 区域 -> 市场列表（对齐 pool.MARKET_SECS 的分组名）
REGION_MARKETS: Dict[str, List[str]] = {
    "a": ["A"], "a_shares": ["A"],
    "hk": ["HK"],
    "us": ["US"],
    "asia": ["JP", "KR", "SG", "IN"],
    "europe": ["UK", "DE", "FR"],
}

# 查不到日历时，最多向前/向后找多少个自然日（避免死循环）
_MAX_WALK_DAYS = 15


# ============================================================
# 时区
# ============================================================

_TZ_CACHE: Dict[str, Any] = {}
_TZ_LOCK = threading.Lock()


def _tz(name: str):
    """取时区对象；缺 tzdata 时抛 RuntimeError 并给出修复指引。"""
    with _TZ_LOCK:
        if name in _TZ_CACHE:
            return _TZ_CACHE[name]
    try:
        tz = ZoneInfo(name)
    except Exception as e:  # ZoneInfoNotFoundError / 缺 tzdata
        raise RuntimeError(
            f"时区 {name} 不可用（{type(e).__name__}: {e}）。"
            "Windows / slim 镜像需先安装 tzdata：pip install tzdata"
        ) from e
    with _TZ_LOCK:
        _TZ_CACHE[name] = tz
    return tz


# ============================================================
# 交易日历（带 TTL 缓存 + 全面降级）
# ============================================================

_CAL_TTL = 300.0  # 日历一天只变一次，缓存 5 分钟足够
_CAL_CACHE: Dict[Tuple[str, str], Tuple[float, Optional[bool]]] = {}
_DERIVED_CACHE: Dict[Tuple[str, str, str], Tuple[float, Any]] = {}
_CAL_LOCK = threading.Lock()


def _calendar_lookup(market: str, d: date) -> Optional[bool]:
    """查 market_calendar。返回 True/False；无记录或 DB 不可用返回 None。

    DB 异常**不写缓存**（否则 DB 恢复后还要等 5 分钟才重新生效）；
    "查到但无记录"会缓存（这是正常业务状态）。
    """
    key = (market, d.isoformat())
    now = _time.monotonic()
    with _CAL_LOCK:
        hit = _CAL_CACHE.get(key)
        if hit and now - hit[0] < _CAL_TTL:
            return hit[1]

    try:
        import db as D  # 延迟导入：session 不得因 db 不可用而整体失效
        val = D.is_trading_day(market, d.isoformat())
    except Exception as e:
        # 未设 DB_HOST / 连接失败 / 表不存在 —— 一律降级为"未校验"，且不缓存
        log.debug("交易日历查询失败（降级为工作日判断）%s %s: %s", market, key[1], e)
        return None

    with _CAL_LOCK:
        _CAL_CACHE[key] = (now, val)
    return val


def _cached(kind: str, market: str, d: date, producer):
    """prev/next 交易日结果的 TTL 缓存（避免 5s 轮询每次都打 DB）。"""
    key = (kind, market, d.isoformat())
    now = _time.monotonic()
    with _CAL_LOCK:
        hit = _DERIVED_CACHE.get(key)
        if hit and now - hit[0] < _CAL_TTL:
            return hit[1]
    val = producer()
    if val is not None:  # 失败（None）不缓存
        with _CAL_LOCK:
            _DERIVED_CACHE[key] = (now, val)
    return val


def clear_calendar_cache() -> None:
    """写入日历后调用，避免 5 分钟内读到旧值。"""
    with _CAL_LOCK:
        _CAL_CACHE.clear()
        _DERIVED_CACHE.clear()


def _is_open_day(market: str, d: date) -> Tuple[bool, bool]:
    """返回 (是否开市, 是否经过日历校验)。

    日历无记录 → 按工作日降级，并标记未校验（PRD §5.1.3 明确要求标注）。
    """
    cal = _calendar_lookup(market, d)
    if cal is not None:
        return cal, True
    return d.weekday() < 5, False


def _prev_trading_day(market: str, d: date) -> Tuple[date, bool]:
    """d 之前最近一个交易日（不含 d）。返回 (日期, 是否经过日历校验)。"""
    def _produce():
        try:
            import db as D
            s = D.prev_trading_day(market, d.isoformat())
            if s:
                return (date.fromisoformat(str(s)[:10]), True)
        except Exception as e:
            log.debug("prev_trading_day 失败（降级）%s %s: %s", market, d, e)
            return None  # DB 异常不缓存

        verified = True
        cur = d
        for _ in range(_MAX_WALK_DAYS):
            cur = cur - timedelta(days=1)
            cal = _calendar_lookup(market, cur)
            if cal is True:
                return (cur, verified)
            if cal is None:
                verified = False
                if cur.weekday() < 5:
                    return (cur, verified)
            # cal is False → 继续往前找
        return (d - timedelta(days=1), False)

    return _cached("prev", market, d, _produce) or (d - timedelta(days=1), False)


def _next_trading_day(market: str, d: date) -> Tuple[date, bool]:
    """d 之后最近一个交易日（不含 d）。返回 (日期, 是否经过日历校验)。"""
    def _produce():
        try:
            import db as D
            s = D.next_trading_day(market, d.isoformat())
            if s:
                return (date.fromisoformat(str(s)[:10]), True)
        except Exception as e:
            log.debug("next_trading_day 失败（降级）%s %s: %s", market, d, e)
            return None  # DB 异常不缓存

        verified = True
        cur = d
        for _ in range(_MAX_WALK_DAYS):
            cur = cur + timedelta(days=1)
            cal = _calendar_lookup(market, cur)
            if cal is True:
                return (cur, verified)
            if cal is None:
                verified = False
                if cur.weekday() < 5:
                    return (cur, verified)
        return (d + timedelta(days=1), False)

    return _cached("next", market, d, _produce) or (d + timedelta(days=1), False)


# ============================================================
# 状态机
# ============================================================

def normalize_market(market: str) -> str:
    """把 SH/SZ/a_shares/hk/... 归一到 MARKETS 的键。未知市场抛 ValueError。"""
    m = (market or "").strip()
    key = _ALIASES.get(m.upper()) or _ALIASES.get(m.lower().upper())
    if key is None:
        raise ValueError(f"未知市场：{market!r}（支持 {sorted(MARKETS)}）")
    return key


def expand_markets(keys: Iterable[str]) -> List[str]:
    """展开区域键（asia/europe/a_shares…）为市场键列表，去重保序。"""
    out: List[str] = []
    for k in keys or []:
        ks = (k or "").strip()
        low = ks.lower()
        if low in REGION_MARKETS:
            for m in REGION_MARKETS[low]:
                if m not in out:
                    out.append(m)
            continue
        try:
            m = normalize_market(ks)
        except ValueError:
            log.warning("忽略未知市场/区域：%r", k)
            continue
        if m not in out:
            out.append(m)
    return out


def market_session(market: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """单市场状态快照。

    now 需为 aware datetime（默认取当前 UTC 时间）；naive 视为北京时间。
    """
    key = normalize_market(market)
    md = MARKETS[key]
    tz = _tz(md.tz)
    bj = _tz(BJ_TZ)

    if now is None:
        now = datetime.now(_tz("UTC"))
    elif now.tzinfo is None:
        now = now.replace(tzinfo=bj)

    local = now.astimezone(tz)
    today = local.date()
    t = local.time()

    open_day, verified = _is_open_day(key, today)

    # ---- phase / status ----
    phase: str
    status: str
    if not open_day:
        phase = "WEEKEND" if today.weekday() >= 5 else "HOLIDAY"
        status = "CLOSED" if phase == "WEEKEND" else "HOLIDAY"
    else:
        in_session = None
        for i, (s, e) in enumerate(md.sessions):
            if s <= t < e:
                in_session = i
                break
        if in_session is not None:
            phase = "MORNING" if in_session == 0 else "AFTERNOON"
            status = "TRADING"
        elif t < md.sessions[0][0]:
            phase = "PRE_OPEN"
            status = "CLOSED"
        elif t >= md.sessions[-1][1]:
            phase = "AFTER_CLOSE"
            status = "CLOSED"
        else:
            phase = "BREAK"  # 午间休市
            status = "CLOSED"

    # ---- last_trading_day ----
    if open_day and t >= md.sessions[0][0]:
        last_td, last_verified = today, verified
    else:
        last_td, last_verified = _prev_trading_day(key, today)

    # ---- next_open ----
    next_open: Optional[datetime] = None
    next_verified = verified
    if open_day:
        for s, _e in md.sessions:
            if t < s:
                next_open = datetime.combine(today, s, tzinfo=tz)
                break
    if next_open is None:
        nxt, next_verified = _next_trading_day(key, today)
        next_open = datetime.combine(nxt, md.sessions[0][0], tzinfo=tz)

    return {
        "market": key,
        "label": md.label,
        "tz": md.tz,
        "status": status,                       # TRADING | CLOSED | HOLIDAY
        "phase": phase,                         # 细分阶段
        "is_trading": status == "TRADING",
        "local_now": local.strftime("%Y-%m-%d %H:%M:%S"),
        "local_date": today.isoformat(),
        "weekday": today.weekday(),             # 0=周一
        "local_now_bj": local.astimezone(bj).strftime("%Y-%m-%d %H:%M:%S"),
        "last_trading_day": last_td.isoformat(),
        "next_open": next_open.strftime("%Y-%m-%d %H:%M:%S"),
        "next_open_bj": next_open.astimezone(bj).strftime("%Y-%m-%d %H:%M:%S"),
        "sessions": [[s.strftime("%H:%M"), e.strftime("%H:%M")] for s, e in md.sessions],
        # 日历校验标记：False 时前端必须提示"节假日未校验"
        "calendar_verified": bool(verified and last_verified and next_verified),
        "calendar_source": "db" if verified else "weekday_fallback",
        "note": md.note,
    }


def any_trading(keys: Iterable[str] = ("A", "HK"),
                now: Optional[datetime] = None) -> bool:
    """任一市场交易中即返回 True（自选跨市场时决定是否高频刷新，PRD §6.1.3）。"""
    for m in expand_markets(keys):
        try:
            if market_session(m, now)["is_trading"]:
                return True
        except Exception as e:  # 单市场异常不能影响整体判断
            log.warning("市场状态判断失败 %s: %s", m, e)
    return False


def quote_ttl(keys: Iterable[str] = ("A", "HK"),
              now: Optional[datetime] = None) -> int:
    """按市场状态给行情缓存 TTL：交易中 3s，休市 30s。"""
    return C.QUOTE_CACHE_TTL if any_trading(keys, now) else C.QUOTE_CACHE_TTL_IDLE


def sessions_snapshot(keys: Iterable[str] = ("A", "HK", "US"),
                      now: Optional[datetime] = None) -> Dict[str, Any]:
    """批量快照，供 `GET /api/market/sessions` 直接返回。"""
    if now is None:
        now = datetime.now(_tz("UTC"))
    markets = expand_markets(keys)
    items = []
    for m in markets:
        try:
            items.append(market_session(m, now))
        except Exception as e:
            log.warning("市场状态异常 %s: %s", m, e)
            items.append({"market": m, "status": "CLOSED", "phase": "UNKNOWN",
                          "is_trading": False, "error": str(e)})
    trading = [i["market"] for i in items if i.get("is_trading")]
    return {
        "markets": items,
        "any_trading": bool(trading),
        "trading_markets": trading,
        "recommended_ttl": C.QUOTE_CACHE_TTL if trading else C.QUOTE_CACHE_TTL_IDLE,
        # 只要有一个市场没校验过日历，就整体提示未校验
        "calendar_verified": all(i.get("calendar_verified") for i in items) if items else False,
        "generated_at": now.astimezone(_tz(BJ_TZ)).strftime("%Y-%m-%d %H:%M:%S"),
    }


# ============================================================
# 供 pipeline 交易日守卫使用（P0-1）
# ============================================================

# 个股市场 → 交易日历市场键（沪深北共用 A 股日历）
STOCK_MARKET_TO_SESSION = {"SH": "A", "SZ": "A", "BJ": "A", "HK": "HK"}


def session_market(stock_market: str) -> str:
    """个股市场（SH/SZ/BJ/HK）→ 交易日历市场键（A/HK）。未知市场抛 ValueError。"""
    m = (stock_market or "").strip().upper()
    if m in STOCK_MARKET_TO_SESSION:
        return STOCK_MARKET_TO_SESSION[m]
    return normalize_market(m)


def _today(market: str, now: Optional[datetime] = None) -> date:
    if now is None:
        now = datetime.now(_tz("UTC"))
    elif now.tzinfo is None:
        now = now.replace(tzinfo=_tz(BJ_TZ))
    return now.astimezone(_tz(MARKETS[normalize_market(market)].tz)).date()


def is_open_day(market: str, d: Optional[date] = None,
                now: Optional[datetime] = None) -> Tuple[bool, bool]:
    """某市场某日是否开市。返回 (是否开市, 是否经过日历校验)。

    日历无记录 → 按工作日降级并标记未校验（不假装已校验）。
    """
    m = normalize_market(market)
    return _is_open_day(m, d or _today(m, now))


def next_trading_day_after(market: str, d: Optional[date] = None,
                           now: Optional[datetime] = None) -> Tuple[date, bool]:
    """d **之后**最近一个交易日（不含 d）。返回 (日期, 是否经过日历校验)。

    预测目标日用：pipeline 22:00 跑，目标日必须是"次一交易日"，
    不能是自然日 +1（周末/节假日会产出僵尸预测 —— P0-1 根因）。
    """
    m = normalize_market(market)
    return _next_trading_day(m, d or _today(m, now))


def can_settle(market: str, target_date: str,
               now: Optional[datetime] = None) -> Tuple[bool, str]:
    """预测能否结算（对账）。返回 (可否结算, 原因)。

    规则（宁可不算，也不拿错价格充数）：
    - target_date 解析失败 → 否
    - target_date 在未来 → 否（目标日未到）
    - target_date 已过期（< 今天）→ 否：目标日收盘价已不可得，用当前价结算会污染命中率
    - target_date == 今天 → 仅当该市场**已收盘**才可结算（盘中/盘前不结算）
    """
    m = normalize_market(market)
    try:
        td = date.fromisoformat(str(target_date)[:10])
    except (ValueError, TypeError):
        return False, f"target_date 非法：{target_date!r}"

    today = _today(m, now)
    if td > today:
        return False, "目标日未到"
    if td < today:
        return False, "目标日已过期（未按目标日收盘价结算，避免用错价格）"

    s = market_session(m, now)
    if s["is_trading"] or s["phase"] in ("PRE_OPEN", "MORNING", "BREAK", "AFTERNOON"):
        return False, f"目标日尚未收盘（{s['phase']}）"
    return True, ""
