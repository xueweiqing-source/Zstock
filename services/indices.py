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
import db as D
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

# `pool.MARKET_SECS` 的分组键 → 本文件的区域键。
# 现在是一一对应，但**不写成 identity**：MARKET_SECS 里混着 `a_turnover`（成交额口径，
# 不是指数），把分组键直接当区域键用会让它漏进指数清单。显式列出来，
# 将来 pool 新增分组时这边查不到就跳过（宁缺不编），不会静默串区域。
_REGION_OF_GROUP: Dict[str, str] = {
    "a_shares": "a_shares",
    "hk": "hk",
    "us": "us",
    "asia": "asia",
    "europe": "europe",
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


# 指数名 → 规范 code（与 `MARKET_SECS` 的 secid 后缀同源）
#
# **为什么必须统一**：同一个指数不同数据源给的 code 完全不一样 ——
# 东财日经给 `N225`、东财美股给 `DJIA`、腾讯美股给 `.DJI`、腾讯富时给 `UKX`。
# code 一旦随源漂移，`index_daily` 的查询键（market|code）就跟着漂，
# 兜底时 `_append_missing` 会认不出"这张卡其实已经在"，于是拉出重复卡片
# （2026-12-11 实测：东财被摘除时 19 张变 23 张，多出来的正是 code 对不上的 4 只）。
# 统一以 `MARKET_SECS` 的后缀为唯一口径，前端/落库/查询三方一致。
NAME_CODE: Dict[str, str] = {
    name: secid.split(".")[-1]
    for group, mapping in S.MARKET_SECS.items()
    if group != "a_turnover"                 # 成交额口径（沪市/深市）不是指数
    for secid, name in mapping.items()
    if name in INDEX_MARKET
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


def _px(v: Any) -> Optional[float]:
    """价格类字段归零：**0 不是有效价格，是「数据源此刻没给」**。

    2026-12-11 真实环境实测的两类假数据：
    - 盘前（09:19）A股 5 个指数 + 港股 3 个指数 `open` 全部为 0.0 → 前端显示"今开 0.00"；
    - 恒生指数 `price` 出现过 0.0（腾讯快照在开盘前时序不稳）。
    两者都违反本文件开头的红线「取不到一律 None，不估算」。0 若原样下发，前端无法区分
    "真的是 0" 与 "没有值"，只能当真实数字渲染 —— 属于最坏的一类错误（看起来是对的）。
    这里统一转 None，前端渲染为「—」。
    """
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):   # NaN / Inf 一律视为无值
        return None
    return None if f == 0 else f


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
    # change_pct 本身没有值时不能留 0（那会被读成"平盘"）
    if pct is not None and not isinstance(pct, (int, float)):
        pct = None
    price = _px(row.get("price"))
    if price is None and pct is not None:
        pct = None          # 没有现价就没有涨跌幅，二者必须同生共死

    return {
        "region": region,
        "region_label": REGIONS[region],
        "name": name,
        "code": NAME_CODE.get(name) or row.get("code"),   # 规范 code，不随数据源漂移
        "market": market,                       # A/HK/US/JP/KR/SG/IN/UK/DE/FR；认不出为 None
        "market_label": SS.MARKETS[market].label if market in SS.MARKETS else None,
        "status": sess.get("status") or "UNKNOWN",
        "phase": sess.get("phase") or "UNKNOWN",
        "status_label": STATUS_LABEL.get(sess.get("status") or "", "—"),
        "phase_label": PHASE_LABEL.get(sess.get("phase") or "", "—"),
        "is_trading": bool(sess.get("is_trading")),
        "calendar_verified": sess.get("calendar_verified"),
        "price": price,
        "open": _px(row.get("open")),
        "prev_close": _px(row.get("prev_close")),
        "high": _px(row.get("high")),
        "low": _px(row.get("low")),
        "change": row.get("change") if price is not None else None,
        "change_pct": pct,
        "amount": amount,
        "amount_yi": round(amount / 1e8, 1) if isinstance(amount, (int, float)) else None,
        "quote_time_local": qt_local,
        "quote_time_bj": qt_bj,
        "quote_time_source": qt_src,            # quote=交易所行情时间 / fetch=快照抓取时点
        "source": row.get("source"),
    }


def _fill_from_index_daily(items: List[Dict[str, Any]],
                           sessions: Dict[str, Dict[str, Any]]) -> None:
    """非交易时段用 `index_daily` 最近交易日补齐 open / prev_close（就地修改）。

    触发条件（缺一不补）：
    - 该市场**不在交易中**：交易中的开高低收应来自实时快照，拿历史行覆盖等于造假；
    - `open` 或 `prev_close` 为空：已经有的值不动，绝不覆盖可信数据。

    补上了就挂 `daily_from` = 数据日期，前端/排查一眼能看出"这行不是实时值"。
    取不到就保持 None（前端显示「—」），**不回退成 0、不做推算**。
    """
    need = [it for it in items
            if not it.get("is_trading")
            and (it.get("open") is None or it.get("prev_close") is None)
            and it.get("market") and it.get("code")]
    if not need:
        return
    try:
        tail = D.index_daily_tail(sorted({it["market"] for it in need}))
    except Exception as e:  # noqa: BLE001  DB 抖动不能让指数栏整体 500
        log.warning("指数日线兜底查询失败（保持 None，不编造）：%s", e)
        return
    for it in need:
        row = tail.get(f'{it["market"]}|{it["code"]}')
        if not row:
            continue
        filled = False
        if it.get("open") is None and row.get("open"):
            it["open"] = row["open"]
            filled = True
        if it.get("prev_close") is None and row.get("prev_close"):
            it["prev_close"] = row["prev_close"]
            filled = True
        if filled:
            it["daily_from"] = row.get("date")


def _expected_indices() -> Dict[tuple, Dict[str, str]]:
    """全市场指数清单 {(market, code): {name, region}}，用于发现"源失败导致卡片消失"。

    与 `MARKET_SECS` 同源（a_turnover 是成交额口径不是指数，排除）。
    """
    out: Dict[tuple, Dict[str, str]] = {}
    for group, mapping in S.MARKET_SECS.items():
        if group == "a_turnover":
            continue
        region = _REGION_OF_GROUP.get(group)
        for secid, name in mapping.items():
            market = INDEX_MARKET.get(name)
            if not market or not region:
                continue
            out[(market, secid.split(".")[-1])] = {"name": name, "region": region}
    return out


def _append_missing(items: List[Dict[str, Any]], groups: List[Dict[str, Any]],
                    wanted: List[str], sessions: Dict[str, Dict[str, Any]]) -> int:
    """把"数据源整块失败而消失"的指数用 `index_daily` 补回来，返回补齐数量。

    **为什么必须补**：2026-12-11 实测东财被 IP 限流时，腾讯备源只覆盖 A股/港股/美股/英股，
    亚太 4 个 + 德法 2 个指数会**静默从页面消失**（画面上看不出"少了几张卡片"，
    比显示"—"更糟）。PRD §11 的统一降级原则是"缓存最后一份 + 标 is_stale + 标数据时间"，
    不是"不显示"。

    补齐的卡片一律 `is_stale=true` + `source=index_daily` + `daily_from=数据日期`，
    现价就是最近一个交易日收盘价，**不冒充实时价**。
    """
    # 用**指数名**做去重键，而不是 (market, code)：
    # 名字是 `INDEX_MARKET` / `NAME_CODE` 的索引键，跨源唯一且稳定；
    # code 会随源漂移（腾讯 `.DJI` vs 东财 `DJIA`），拿它比对会漏判 → 重复卡片。
    have = {it.get("name") for it in items}
    expected = _expected_indices()
    missing = [(k, v) for k, v in expected.items()
               if v["name"] not in have and v["region"] in wanted]
    if not missing:
        return 0
    try:
        tail = D.index_daily_tail(sorted({k[0] for k, _ in missing}))
    except Exception as e:  # noqa: BLE001
        log.warning("补齐缺失指数失败（宁缺不编）：%s", e)
        return 0

    pushed = 0
    for (market, code), meta in missing:
        row = tail.get(f"{market}|{code}")
        if not row or not row.get("close"):
            continue                     # 日线也没有 → 保持缺失，不编造
        close = _px(row.get("close"))
        prev = _px(row.get("prev_close"))
        change = round(close - prev, 4) if prev else None
        pct = round((close / prev - 1) * 100, 2) if prev else None
        sess = sessions.get(market) or {}
        card = {
            "region": meta["region"],
            "region_label": REGIONS[meta["region"]],
            "name": meta["name"],
            "code": code,
            "market": market,
            "market_label": SS.MARKETS[market].label if market in SS.MARKETS else None,
            "status": sess.get("status") or "UNKNOWN",
            "phase": sess.get("phase") or "UNKNOWN",
            "status_label": STATUS_LABEL.get(sess.get("status") or "", "—"),
            "phase_label": PHASE_LABEL.get(sess.get("phase") or "", "—"),
            "is_trading": bool(sess.get("is_trading")),
            "calendar_verified": sess.get("calendar_verified"),
            "price": close, "open": _px(row.get("open")), "prev_close": prev,
            "high": _px(row.get("high")), "low": _px(row.get("low")),
            "change": change, "change_pct": pct,
            "amount": None, "amount_yi": None,
            "quote_time_local": f'{row.get("date")} 00:00:00',
            "quote_time_bj": None,
            "quote_time_source": "daily",   # 明确：这是日线收盘，不是撮合时点
            "source": "index_daily",
            "is_stale": True,               # 数据源整块失败，非实时
            "daily_from": row.get("date"),
        }
        items.append(card)
        for g in groups:
            if g["region"] == meta["region"]:
                g["items"].append(card)
                break
        pushed += 1
    if pushed:
        log.warning("指数源失败：%d 张卡片用 index_daily 兜底（已标 is_stale）", pushed)
    return pushed


def _dedupe(items: List[Dict[str, Any]], groups: List[Dict[str, Any]]) -> int:
    """按指数名去重（就地修改），返回剔除数量。

    上游任何一环多吐一张（备源拼接、缓存污染、日线兜底误判），首页就会出现
    「同一个指数两张卡」。这里做最后一道闸：**保留先出现的那张**
    （实时卡永远排在深度兜底的 `is_stale` 卡之前），后面的丢弃。
    只记录、不悄悄吞掉——数量不为 0 就说明上游还有问题，日志里留痕。
    """
    seen, keep = set(), []
    for it in items:
        key = it.get("name")
        if key in seen:
            continue
        seen.add(key)
        keep.append(it)
    dropped = len(items) - len(keep)
    if dropped:
        log.warning("指数卡片按名称去重：剔除 %d 张重复（上游应查）", dropped)
        items[:] = keep
        for g in groups:
            names, gkeep = set(), []
            for it in g["items"]:
                if it.get("name") in names:
                    continue
                names.add(it.get("name"))
                gkeep.append(it)
            g["items"] = gkeep
    return dropped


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
    for region in wanted:
        rows = [_card(r, region, sessions, fetched_at) for r in raw.get(region, [])]
        for it in rows:
            items.append(it)
        groups.append({"region": region, "label": REGIONS[region], "items": rows})

    # P0-5 兜底 ①：非交易时段（休市/盘前）开收缺失时，用 index_daily 最近交易日补。
    # 一次查询取全部市场，不给 19 张卡片各查一次库。
    _fill_from_index_daily(items, sessions)
    # P0-5 兜底 ②：数据源整块失败导致卡片整体消失时，用 index_daily 补回并标 is_stale。
    # 必须放在 ① 之后：① 只处理"卡还在但字段缺"，② 处理"卡没了"。
    _append_missing(items, groups, wanted, sessions)
    # 最后一道闸：任何上游多吐的重复卡都在这里丢掉（保留先出现的）
    _dedupe(items, groups)

    # 聚合口径在兜底之后统一算：兜底可能塞进 is_trading 的卡片（罕见：源失败但市场在交易），
    # 也可能带来新的 calendar_verified 值，算早了 any_trading 会漏、refresh_interval 会误判为 0。
    any_trading = any(it["is_trading"] for it in items)
    verified_flags = [bool(it["calendar_verified"]) for it in items
                      if it["calendar_verified"] is not None]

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
