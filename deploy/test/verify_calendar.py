#!/usr/bin/env python3
"""交易日历（market_calendar）验收

为什么单独一个验收：交易日历错了不会报错，只会**静默**在节假日产出预测、
或把"次一交易日"算错，然后污染回测基准。所以必须拿已知事实逐条对。

覆盖：
A. 节假日表本身（services/holidays.py）：来源年份、关键日期命中、未知年份返回 None
B. 日历同步产物（market_calendar 表）：覆盖范围、幂等、与指数日线一致
C. 已知交易日/休市日逐条核对（含"调休上班的周六"这个最容易错的口径）
D. 状态机消费端：calendar_verified / calendar_source / 次一交易日
E. 降级行为不被伪造：未覆盖市场必须仍是 weekday_fallback

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_calendar.py

**日历为空时会自动调用 deploy/sync_calendar.py 补齐**（需要网络）：
`verify_session.py` / `verify_p0_1_guard.py` 会 `DELETE FROM market_calendar` 做幂等准备，
如果先跑它们再跑本脚本，表就是空的。与其让人记顺序，不如自己把前置条件补上。

本脚本只对 market_calendar 做补齐（upsert，不删除），可在生产库上安全运行。
"""
import os
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")

import config as C      # noqa: E402
import db as D          # noqa: E402
from services import holidays as H  # noqa: E402
from services import providers as S  # noqa: E402
from services import session as SS   # noqa: E402

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def _calendar_rows(market: str) -> int:
    with D.get_conn() as conn:
        cur = D._exec(conn, "SELECT COUNT(*) n FROM market_calendar WHERE market=%s", (market,))
        return int((D._rows(cur)[0] or {}).get("n") or 0)


def ensure_calendar() -> None:
    """日历为空时自动补齐（前置条件比让人记脚本顺序可靠）。"""
    missing = [m for m in ("A", "HK") if _calendar_rows(m) == 0]
    if not missing:
        return
    print(f"\n[准备] {missing} 的日历为空（可能被 verify_session/verify_p0_1_guard 清过），"
          "自动同步 …")
    try:
        import sync_calendar as SC
        for m in missing:
            SC.sync_market(m, 640, 400, dry_run=False)
    except Exception as e:  # noqa: BLE001
        print(f"[准备失败] 自动同步出错：{e}")
        print("           请手动执行：python deploy/sync_calendar.py")


def main() -> int:
    print("=" * 68)
    print("交易日历验收（market_calendar）")
    print("=" * 68)
    D.init_db()
    ensure_calendar()

    # ==========================================================
    print("\nA. 节假日表（services/holidays.py）")
    # ==========================================================
    for mkt in ("A", "HK"):
        years = H.covered_years(mkt)
        check(f"{mkt} 至少覆盖 2026/2027", {2026, 2027} <= set(years), f"实际 {years}")

    # 未知年份必须返回 None（不能是空 dict，否则会被当成"全年无假期"）
    check("A 未知年份返回 None（不是空 dict）", H.holidays_of_year("A", 2099) is None,
          repr(H.holidays_of_year("A", 2099)))
    check("HK 未知年份返回 None", H.holidays_of_year("HK", 2099) is None)
    check("未知市场的假期表为空且不报错", H.holidays_of_year("XX", 2026) is None)

    # 官方公布的几个锚点
    check("A 2026-02-17 是春节", H.is_holiday("A", "2026-02-17") is True)
    check("A 2026-10-01 是国庆", H.is_holiday("A", "2026-10-01") is True)
    check("A 2026-04-03 不是假期（清明是 4/4-4/6）", H.is_holiday("A", "2026-04-03") is False)
    check("A 2026-12-25 不是假期（中国不过圣诞）", H.is_holiday("A", "2026-12-25") is False)
    check("HK 2026-04-03 是耶稣受难节", H.is_holiday("HK", "2026-04-03") is True)
    check("HK 2026-12-25 是圣诞节", H.is_holiday("HK", "2026-12-25") is True)
    check("HK 2026-02-17 是农历年初一", H.is_holiday("HK", "2026-02-17") is True)
    check("A 2027-02-08 在春节假期内（2/5-2/13）", H.is_holiday("A", "2027-02-08") is True)
    check("HK 2027-02-08 是农历年初三", H.is_holiday("HK", "2027-02-08") is True)
    check("A/HK 假期表不同（不能共用）",
          set(H.holidays_of_year("A", 2026)) != set(H.holidays_of_year("HK", 2026)))

    # ==========================================================
    print("\nB. 日历同步产物（market_calendar）")
    # ==========================================================
    today = C.now_bj().date().isoformat()
    for mkt in ("A", "HK"):
        with D.get_conn() as conn:
            cur = D._exec(conn, """
                SELECT COUNT(*) n, MIN(`date`) d0, MAX(`date`) d1,
                       SUM(is_trading_day=1) opens
                FROM market_calendar WHERE market=%s""", (mkt,))
            stat = D._rows(cur)[0]
        n = int(stat["n"] or 0)
        check(f"{mkt} 日历已同步（{n} 行）", n > 500, f"实际 {n} 行，先跑 deploy/sync_calendar.py")
        if n == 0:
            continue
        check(f"{mkt} 覆盖到今天及以后",
              str(stat["d1"]) >= today, f"最远只到 {stat['d1']}")
        check(f"{mkt} 含历史区间", str(stat["d0"]) <= "2025-12-31", f"最早 {stat['d0']}")

        # 与指数日线对账：日历里的交易日必须和"指数真正有 K 线"的日子一致
        mk, code, _ = {"A": ("SH", "000001", ""), "HK": ("HK", "HSI", "")}[mkt]
        rows = S.fetch_index_kline(mk, code, days=60)
        hist_dates = {r["date"] for r in rows}
        with D.get_conn() as conn:
            cur = D._exec(conn, """
                SELECT `date` FROM market_calendar
                WHERE market=%s AND is_trading_day=1 AND `date` BETWEEN %s AND %s""",
                (mkt, min(hist_dates), max(hist_dates)))
            cal_dates = {str(r["date"]) for r in D._rows(cur)}
        check(f"{mkt} 近 60 交易日与指数日线完全一致",
              cal_dates == hist_dates,
              f"仅日历有 {sorted(cal_dates - hist_dates)[:3]} / 仅日线有 {sorted(hist_dates - cal_dates)[:3]}")

    # ==========================================================
    print("\nC. 已知交易日/休市日逐条核对")
    # ==========================================================
    # (market, date, 期望 is_trading_day, 说明)
    CASES = [
        ("A", "2026-01-01", 0, "元旦"),
        ("A", "2026-02-13", 1, "春节前最后交易日"),
        ("A", "2026-02-14", 0, "调休上班的周六 —— 交易所不开市"),
        ("A", "2026-02-17", 0, "春节"),
        ("A", "2026-02-23", 0, "春节最后一天"),
        ("A", "2026-02-24", 1, "春节后首个交易日"),
        ("A", "2026-04-03", 1, "清明前一日（清明 4/4-4/6 放假，4/3 是周五照常开市）"),
        ("A", "2026-05-01", 0, "劳动节"),
        ("A", "2026-06-19", 0, "端午"),
        ("A", "2026-09-25", 0, "中秋"),
        ("A", "2026-10-01", 0, "国庆"),
        ("A", "2026-10-07", 0, "国庆最后一天"),
        ("A", "2026-10-08", 1, "国庆后首个交易日"),
        ("A", "2026-12-25", 1, "圣诞（A 股开市）"),
        ("A", "2027-02-08", 0, "2027 春节"),
        ("HK", "2026-02-17", 0, "农历年初一"),
        ("HK", "2026-04-03", 0, "耶稣受难节"),
        ("HK", "2026-04-07", 0, "复活节星期一翌日"),
        ("HK", "2026-07-01", 0, "香港特区成立纪念日"),
        ("HK", "2026-10-01", 0, "国庆日"),
        ("HK", "2026-12-25", 0, "圣诞节"),
        ("HK", "2026-04-08", 1, "复活节后首个交易日"),
        ("HK", "2027-02-08", 0, "2027 农历年初三"),
    ]
    seen = set()
    for mkt, d, expect, desc in CASES:
        if (mkt, d) in seen:
            continue
        seen.add((mkt, d))
        got = D.is_trading_day(mkt, d)
        check(f"{mkt} {d} 应{'开市' if expect else '休市'}（{desc}）",
              got is not None and int(got) == expect, f"实际 {got}")

    # 周末一律不开市（含国务院安排上班的调休日）
    check("A 2026-02-28（调休上班的周六）休市", D.is_trading_day("A", "2026-02-28") == 0)
    check("A 2026-05-09（调休上班的周六）休市", D.is_trading_day("A", "2026-05-09") == 0)
    check("A 2026-09-20（调休上班的周日）休市", D.is_trading_day("A", "2026-09-20") == 0)
    check("A 2026-10-10（调休上班的周六）休市", D.is_trading_day("A", "2026-10-10") == 0)

    # ==========================================================
    print("\nD. 状态机消费端")
    # ==========================================================
    now = C.now_bj()
    for mkt in ("A", "HK"):
        s = SS.market_session(mkt, now)
        check(f"{mkt} calendar_verified = True", s.get("calendar_verified") is True,
              str(s.get("calendar_verified")))
        check(f"{mkt} calendar_source = db", s.get("calendar_source") == "db",
              str(s.get("calendar_source")))

    # 次一交易日：锚定到已知假期窗口
    A_SPRING = now.replace(year=2027, month=2, day=10, hour=22, minute=0, second=0, microsecond=0)
    td, ok = SS.next_trading_day_after("A", now=A_SPRING)
    check("A 2027-02-10（春节中）次一交易日 = 2027-02-15",
          td.isoformat() == "2027-02-15" and ok, f"实际 {td} verified={ok}")

    A_NAT = now.replace(year=2026, month=9, day=30, hour=22, minute=0, second=0, microsecond=0)
    td, ok = SS.next_trading_day_after("A", now=A_NAT)
    check("A 2026-09-30（国庆前夜）次一交易日 = 2026-10-08",
          td.isoformat() == "2026-10-08" and ok, f"实际 {td} verified={ok}")

    HK_NAT = now.replace(year=2026, month=9, day=30, hour=22, minute=0, second=0, microsecond=0)
    td, ok = SS.next_trading_day_after("HK", now=HK_NAT)
    check("HK 2026-09-30 次一交易日 = 2026-10-02（10/1 国庆日休市）",
          td.isoformat() == "2026-10-02" and ok, f"实际 {td} verified={ok}")

    # ==========================================================
    print("\nE. 未覆盖市场必须保持如实降级（不得伪造已验证）")
    # ==========================================================
    for mkt in ("US", "JP", "KR", "SG", "IN", "UK", "DE", "FR"):
        s = SS.market_session(mkt, now)
        check(f"{mkt} 仍为 weekday_fallback（无可靠日历源）",
              s.get("calendar_source") == "weekday_fallback"
              and s.get("calendar_verified") is False,
              f"source={s.get('calendar_source')} verified={s.get('calendar_verified')}")

    # ==========================================================
    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  ✗ " + f)
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
