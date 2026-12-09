#!/usr/bin/env python3
"""验证 P0-1 交易日守卫（run_pipeline.py + services/session.py）。

覆盖：
A. session 新增公开接口（session_market / is_open_day / next_trading_day_after / can_settle）
B. 交易日守卫：周末/节假日跳过、交易日放行、日历缺失降级标注
C. 跳过时只落一条 runs（is_trading_day=0 + skipped_reason），不产出预测
D. 分市场 target_date（A股/港股日历不同）真的落库
E. 结算守卫：目标日未到 / 已过期 / 盘中 → 不结算；已收盘 → 结算
F. --force 强制运行标记 run_type=manual

用法：
    DB_HOST=127.0.0.1 DB_PORT=13306 DB_USER=zstock DB_PASSWORD=<测试容器口令> DB_NAME=zstock \
    SF_ADMIN_PASSWORD=x python deploy/test/verify_p0_1_guard.py
"""
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")

import db as D  # noqa: E402
import run_pipeline as P  # noqa: E402
from _guard import require_test_db  # noqa: E402
from services import session as SS  # noqa: E402

HAS_DB = bool(os.environ.get("DB_HOST"))
if HAS_DB:
    D.init_db()

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


def bj(y, mo, d, h=22, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo("Asia/Shanghai"))


def clean():
    if not HAS_DB:
        return
    require_test_db("deploy/test/verify_p0_1_guard.py")
    with D.get_conn() as conn:
        for t in ("news_items", "quotes_snap", "predictions", "pool_items", "reports",
                  "runs", "task_logs", "market_calendar"):
            D._exec(conn, f"DELETE FROM `{t}`")
    SS.clear_calendar_cache()


def seed_calendar(market: str, d0: date, days: int, closed=()):
    rows = []
    for i in range(days):
        d = d0 + timedelta(days=i)
        is_open = 1 if (d.weekday() < 5 and d.isoformat() not in closed) else 0
        rows.append({"date": d.isoformat(), "is_trading_day": is_open})
    D.upsert_calendar(market, rows)
    SS.clear_calendar_cache()


print("=" * 72)
print("A. session 公开接口")
print("=" * 72)
check("session_market(SH/SZ/BJ) = A",
      all(SS.session_market(m) == "A" for m in ("SH", "SZ", "BJ")))
check("session_market(HK) = HK", SS.session_market("HK") == "HK")
try:
    SS.session_market("MARS")
    check("未知市场抛 ValueError", False)
except ValueError:
    check("未知市场抛 ValueError", True)

clean()
o, v = SS.is_open_day("A", date(2026, 12, 7))
check("无日历：周一 is_open_day=(True, False)", o is True and v is False, f"{o}/{v}")
o, v = SS.is_open_day("A", date(2026, 12, 5))
check("无日历：周六 is_open_day=(False, False)", o is False and v is False, f"{o}/{v}")
td, v = SS.next_trading_day_after("A", date(2026, 12, 5))
check("无日历：周六的次一交易日 = 周一（跳周末）", td == date(2026, 12, 7) and v is False,
      f"{td}/{v}")
td, v = SS.next_trading_day_after("A", date(2026, 12, 7))
check("无日历：周一的次一交易日 = 周二（不是自然日+1 兜底到周末）",
      td == date(2026, 12, 8), f"{td}")

print("\n" + "=" * 72)
print("B. can_settle 结算守卫")
print("=" * 72)
ok, why = SS.can_settle("A", "2026-12-31", now=bj(2026, 12, 7, 22))
check("目标日在未来 → 不可结算", ok is False and "未到" in why, why)
ok, why = SS.can_settle("A", "2026-12-01", now=bj(2026, 12, 7, 22))
check("目标日已过期 → 不可结算（不用错价格）", ok is False and "过期" in why, why)
ok, why = SS.can_settle("A", "2026-12-07", now=bj(2026, 12, 7, 10, 0))
check("目标日=今天且盘中 → 不可结算", ok is False and "尚未收盘" in why, why)
ok, why = SS.can_settle("A", "2026-12-07", now=bj(2026, 12, 7, 22, 0))
check("目标日=今天且已收盘 → 可结算", ok is True, why)
ok, why = SS.can_settle("A", "not-a-date", now=bj(2026, 12, 7, 22))
check("target_date 非法 → 不可结算", ok is False and "非法" in why, why)

print("\n" + "=" * 72)
print("C. 交易日守卫判定")
print("=" * 72)
clean()
g = P.trading_day_guard(bj(2026, 12, 5, 22))       # 周六
check("周六 → 不跑", g["run"] is False and g["open_markets"] == [], str(g))
check("周六 reason 提到休市", "休市" in g["reason"], g["reason"])
check("无日历 → verified=False", g["verified"] is False)

g = P.trading_day_guard(bj(2026, 12, 7, 22))       # 周一
check("周一 → 跑（A+HK 都开）", g["run"] is True and g["open_markets"] == ["A", "HK"],
      str(g["open_markets"]))

if HAS_DB:
    # 造日历：12-08 A股休市（HK 正常）→ 仍要跑，但只产出港股预测
    seed_calendar("A", date(2026, 12, 1), 31, closed=("2026-12-08",))
    seed_calendar("HK", date(2026, 12, 1), 31)
    g = P.trading_day_guard(bj(2026, 12, 8, 22))
    check("A股休市+港股开市 → 仍跑，open=[HK]",
          g["run"] is True and g["open_markets"] == ["HK"] and g["closed_markets"] == ["A"],
          f"{g['open_markets']} / {g['closed_markets']}")
    check("有日历 → verified=True", g["verified"] is True)

    seed_calendar("A", date(2026, 12, 1), 31, closed=("2026-12-08",))
    seed_calendar("HK", date(2026, 12, 1), 31, closed=("2026-12-08",))
    g = P.trading_day_guard(bj(2026, 12, 8, 22))
    check("A股港股同日休市 → 不跑", g["run"] is False and g["verified"] is True, g["reason"])

    print("\n" + "=" * 72)
    print("D. 分市场 target_date（A股/港股日历不同）")
    print("=" * 72)
    seed_calendar("A", date(2026, 12, 1), 31, closed=("2026-12-08",))
    seed_calendar("HK", date(2026, 12, 1), 31)
    a_td, a_v = SS.next_trading_day_after("A", date(2026, 12, 7))
    hk_td, hk_v = SS.next_trading_day_after("HK", date(2026, 12, 7))
    check("A股 12-07 的目标日 = 12-09（12-08 休市）", a_td == date(2026, 12, 9), str(a_td))
    check("港股 12-07 的目标日 = 12-08", hk_td == date(2026, 12, 8), str(hk_td))
    check("两市场目标日不同（证明分市场计算）", a_td != hk_td)
    check("有日历 → verified=True", a_v and hk_v)

    # 落库验证：save_run 用个股自带 target_date
    clean()
    seed_calendar("A", date(2026, 12, 1), 31, closed=("2026-12-08",))
    seed_calendar("HK", date(2026, 12, 1), 31)
    result = {
        "meta": {
            "run_id": "20261207_220000", "generated_at": "2026-12-07 22:00:00",
            "report_date": "2026-12-07", "run_weekday": "周一", "news_window": "测试",
            "is_trading_day": 1, "skipped_reason": None,
            "target_date": a_td.isoformat(), "run_type": "scheduled",
        },
        "pool": {}, "market_forecast": {}, "news": {}, "news_list": [],
        "stocks": [
            {"code": "600519", "market": "SH", "name": "贵州茅台",
             "cross": {"direction": "看涨", "confidence": "高", "confidence_score": 85.0},
             "quote": {"price": 1500.0}, "target_date": a_td.isoformat()},
            {"code": "00700", "market": "HK", "name": "腾讯控股",
             "cross": {"direction": "看跌", "confidence": "中", "confidence_score": 60.0},
             "quote": {"price": 400.0}, "target_date": hk_td.isoformat()},
            {"code": "000001", "market": "SZ", "name": "无 target_date 的兜底标的",
             "cross": {"direction": "震荡", "confidence": "低", "confidence_score": 40.0},
             "quote": {"price": 10.0}},
        ],
    }
    D.save_run(result)
    with D.get_conn() as conn:
        rows = D._rows(D._exec(conn, """
            SELECT code, market, target_date, confidence_score, run_type
            FROM predictions WHERE run_id=%s ORDER BY code""", ("20261207_220000",)))
    by_code = {r["code"]: r for r in rows}
    # 注意：MySQL DATE 列返回 datetime.date 对象，比较前统一转字符串
    check("A股个股 target_date = 12-09",
          str(by_code["600519"]["target_date"]) == "2026-12-09",
          str(by_code["600519"]["target_date"]))
    check("港股个股 target_date = 12-08",
          str(by_code["00700"]["target_date"]) == "2026-12-08",
          str(by_code["00700"]["target_date"]))
    check("无个股 target_date 时回退 meta（12-09）",
          str(by_code["000001"]["target_date"]) == "2026-12-09",
          str(by_code["000001"]["target_date"]))
    check("confidence_score 落库（P0-3）",
          by_code["600519"]["confidence_score"] == 85.0,
          str(by_code["600519"]["confidence_score"]))
    check("run_type 落库", by_code["600519"]["run_type"] == "scheduled")

    print("\n" + "=" * 72)
    print("E. 跳过时只落一条 runs，不产出预测")
    print("=" * 72)
    clean()
    g = P.trading_day_guard(bj(2026, 12, 5, 22))
    summary = P.save_skipped_run("20261205_220000", bj(2026, 12, 5, 22), g)
    check("返回 skipped=True", summary.get("skipped") is True, str(summary))
    with D.get_conn() as conn:
        runs = D._rows(D._exec(conn, "SELECT * FROM runs WHERE run_id=%s",
                               ("20261205_220000",)))
        preds = D._rows(D._exec(conn, "SELECT COUNT(*) c FROM predictions WHERE run_id=%s",
                                ("20261205_220000",)))
    check("runs 落 1 条", len(runs) == 1)
    check("is_trading_day = 0", runs and int(runs[0]["is_trading_day"]) == 0,
          str(runs[0]["is_trading_day"]) if runs else "")
    check("skipped_reason 非空", bool(runs and runs[0]["skipped_reason"]),
          runs[0]["skipped_reason"] if runs else "")
    check("predictions 0 条（不产出僵尸预测）", preds and int(preds[0]["c"]) == 0,
          str(preds[0]["c"]) if preds else "")

    print("\n" + "=" * 72)
    print("F. 结算守卫（run_backtest 跳过不满足条件的预测）")
    print("=" * 72)
    clean()
    seed_calendar("A", date(2026, 12, 1), 31)
    # 造 3 条未结算预测：目标日已过期 / 目标日=今天 / 无 target_date（1.x 遗留）
    D.save_run({
        "meta": {"run_id": "20261201_220000", "generated_at": "2026-12-01 22:00:00",
                 "report_date": "2026-12-01", "run_weekday": "周二", "news_window": "测试",
                 "is_trading_day": 1, "target_date": "2026-12-02", "run_type": "scheduled"},
        "pool": {}, "market_forecast": {}, "news": {}, "news_list": [],
        "stocks": [
            {"code": "600519", "market": "SH", "name": "过期",
             "cross": {"direction": "看涨"}, "quote": {"price": 100.0},
             "target_date": "2026-12-01"},
            {"code": "000001", "market": "SZ", "name": "今天",
             "cross": {"direction": "看涨"}, "quote": {"price": 100.0},
             "target_date": "2026-12-07"},
        ],
    })
    # 1.x 遗留行必须直接插 NULL（save_run 会用 meta.target_date 兜底，模拟不出来）
    with D.get_conn() as conn:
        D._exec(conn, """INSERT INTO predictions
            (run_id, code, market, name, direction, confidence, price_at_pred, created_at,
             target_date, run_type)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NULL,%s)""",
                ("20261130_220000", "300750", "SZ", "遗留无目标日", "看涨", "中",
                 100.0, "2026-11-30 22:00:00", "scheduled"))
    pending = D.list_unverified_predictions("20261207_220000")
    check("待对账 3 条", len(pending) == 3, str(len(pending)))
    reasons = {}
    for p in pending:
        td = p.get("target_date")
        if not td:
            reasons.setdefault("legacy", []).append(p["code"])
            continue
        ok, why = SS.can_settle(SS.session_market(p["market"]), str(td),
                               now=bj(2026, 12, 7, 22))
        (reasons.setdefault("settle", []) if ok else reasons.setdefault(why, [])).append(p["code"])
    check("过期目标日被跳过", "600519" in reasons.get("目标日已过期（未按目标日收盘价结算，避免用错价格）", []),
          str(reasons))
    check("今天已收盘 → 可结算", "000001" in reasons.get("settle", []), str(reasons))
    check("无 target_date → 走遗留路径", "300750" in reasons.get("legacy", []), str(reasons))
    # 盘中调用：今天目标日不可结算
    ok, why = SS.can_settle("A", "2026-12-07", now=bj(2026, 12, 7, 10, 30))
    check("盘中不结算（避免用盘中价当收盘价）", ok is False, why)

    print("\n" + "=" * 72)
    print("G. --force 识别")
    print("=" * 72)
    old_argv = sys.argv[:]
    try:
        sys.argv = ["run_pipeline.py"]
        os.environ.pop("SF_FORCE_RUN", None)
        check("默认不强制", P.force_run() is False)
        sys.argv = ["run_pipeline.py", "--force"]
        check("--force 生效", P.force_run() is True)
        sys.argv = ["run_pipeline.py"]
        os.environ["SF_FORCE_RUN"] = "1"
        check("SF_FORCE_RUN=1 生效", P.force_run() is True)
    finally:
        sys.argv = old_argv
        os.environ.pop("SF_FORCE_RUN", None)
    clean()
else:
    print("   （跳过 DB 相关部分：未设置 DB_HOST）")

print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print("全部通过：交易日守卫、分市场目标日、结算守卫、跳过落库均正常。")
print("=" * 72)
