"""K 线周期聚合（PRD §5.3.4「周期：日 / 周 / 月（周月由日线聚合）」）

数据源只提供日线，周/月线一律**由日线聚合**得到，口径固定：
    开 = 区间首日开盘、收 = 区间末日收盘、高 = 区间最高、低 = 区间最低、量 = 区间累加
柱子的 `date` 取区间内**最后一个交易日**（同花顺习惯：周线标周五/当周最后交易日）。

聚合失败（日期解析不了）时保留原顺序整段丢弃该行，绝不猜。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List

log = logging.getLogger("services.klines")

PERIODS = ("day", "week", "month")

_DATE_FORMATS = ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d")


def _parse_date(raw: Any) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw or "").strip()
    if not s:
        return None
    if "T" in s or " " in s:          # 兼容 "2026-12-08T00:00:00" / "2026-12-08 00:00:00"
        s = s.replace("T", " ").split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _bucket_key(d: date, period: str) -> str:
    if period == "week":
        y, w, _ = d.isocalendar()     # ISO 周：跨年周不会错并
        return f"{y}-W{w:02d}"
    return d.strftime("%Y-%m")


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def aggregate(rows: List[Dict[str, Any]], period: str = "day") -> List[Dict[str, Any]]:
    """把日线聚合成周/月线。period=day 时原样返回（浅拷贝）。"""
    period = (period or "day").strip().lower()
    if period not in PERIODS:
        raise ValueError(f"period 需为 {'/'.join(PERIODS)}")
    if period == "day" or not rows:
        return [dict(r) for r in rows]

    out: List[Dict[str, Any]] = []
    cur_key = None
    cur: Dict[str, Any] = {}
    for r in rows:
        d = _parse_date(r.get("date"))
        if d is None:
            log.debug("K 线日期无法解析，跳过该行: %r", r.get("date"))
            continue
        key = _bucket_key(d, period)
        if key != cur_key:
            if cur:
                out.append(cur)
            cur_key = key
            cur = {
                "date": d.isoformat(),
                "open": _num(r.get("open")),
                "close": _num(r.get("close")),
                "high": _num(r.get("high")),
                "low": _num(r.get("low")),
                "volume": _num(r.get("volume")),
            }
            continue

        # 同区间：累加/极值
        close = _num(r.get("close"))
        if close is not None:
            cur["close"] = close            # 区间末日收盘
        cur["date"] = d.isoformat()         # 标区间内最后交易日
        high = _num(r.get("high"))
        if high is not None:
            cur["high"] = high if cur["high"] is None else max(cur["high"], high)
        low = _num(r.get("low"))
        if low is not None:
            cur["low"] = low if cur["low"] is None else min(cur["low"], low)
        vol = _num(r.get("volume"))
        if vol is not None:
            cur["volume"] = vol if cur["volume"] is None else cur["volume"] + vol

    if cur:
        out.append(cur)
    return out
