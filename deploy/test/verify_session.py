#!/usr/bin/env python3
"""验证市场交易时段状态机（services/session.py）。

覆盖：时区 / A股·港股·美股各时点 phase / 跨时区与夏令时 / 周末 / 日历降级与校验 /
prev|next_trading_day DAO / any_trading·quote_ttl / 区域展开 / API 端点。

用法：
    DB_HOST=127.0.0.1 DB_PORT=13306 DB_USER=zstock DB_PASSWORD=<测试容器口令> DB_NAME=zstock \
    SF_ADMIN_PASSWORD=x python deploy/test/verify_session.py
"""
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")

import config as C  # noqa: E402
import db as D  # noqa: E402
from _guard import require_test_db  # noqa: E402
from services import session as SS  # noqa: E402

HAS_DB = bool(os.environ.get("DB_HOST"))
if not HAS_DB:
    print("[提示] 未设置 DB_HOST：日历相关用例将走降级路径（calendar_verified=False）")
else:
    D.init_db()  # 建表（22 张），否则 market_calendar 不存在

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


def bj(y, mo, d, h, mi, s=0):
    """构造北京时间 aware datetime。"""
    from zoneinfo import ZoneInfo
    return datetime(y, mo, d, h, mi, s, tzinfo=ZoneInfo("Asia/Shanghai"))


def clean_calendar():
    if not HAS_DB:
        return
    require_test_db("deploy/test/verify_session.py")
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM market_calendar")
    SS.clear_calendar_cache()


print("=" * 72)
print("A. 时区可用性（zoneinfo + tzdata）")
print("=" * 72)
for name in ("Asia/Shanghai", "Asia/Hong_Kong", "America/New_York",
             "Asia/Seoul", "Asia/Tokyo", "Europe/London", "Europe/Berlin",
             "Europe/Paris", "Asia/Singapore", "Asia/Kolkata", "UTC"):
    try:
        SS._tz(name)
        check(f"{name} 可用", True)
    except Exception as e:
        check(f"{name} 可用", False, str(e)[:80])

print("\n" + "=" * 72)
print("B. A股时段边界（2026-12-07 周一，北京时间）")
print("=" * 72)
clean_calendar()
CASES_A = [
    ("09:00 盘前", bj(2026, 12, 7, 9, 0), "CLOSED", "PRE_OPEN"),
    ("09:29:59 盘前", bj(2026, 12, 7, 9, 29, 59), "CLOSED", "PRE_OPEN"),
    ("09:30 开盘", bj(2026, 12, 7, 9, 30), "TRADING", "MORNING"),
    ("11:29 盘中", bj(2026, 12, 7, 11, 29), "TRADING", "MORNING"),
    ("11:30 午休（end 开区间）", bj(2026, 12, 7, 11, 30), "CLOSED", "BREAK"),
    ("12:59 午休", bj(2026, 12, 7, 12, 59), "CLOSED", "BREAK"),
    ("13:00 午后开盘", bj(2026, 12, 7, 13, 0), "TRADING", "AFTERNOON"),
    ("14:59:59 盘中", bj(2026, 12, 7, 14, 59, 59), "TRADING", "AFTERNOON"),
    ("15:00 收盘", bj(2026, 12, 7, 15, 0), "CLOSED", "AFTER_CLOSE"),
    ("21:00 夜间", bj(2026, 12, 7, 21, 0), "CLOSED", "AFTER_CLOSE"),
]
for label, now, st, ph in CASES_A:
    s = SS.market_session("A", now)
    check(f"A股 {label} → {st}/{ph}", s["status"] == st and s["phase"] == ph,
          f"实际 {s['status']}/{s['phase']}")

s = SS.market_session("SH", bj(2026, 12, 7, 10, 0))
check("别名 SH → A", s["market"] == "A" and s["label"] == "A股")
s = SS.market_session("sz", bj(2026, 12, 7, 10, 0))
check("别名 sz → A（大小写不敏感）", s["market"] == "A")

print("\n" + "=" * 72)
print("C. 港股时段（与 A 股不同：12:00 午休、16:00 收盘）")
print("=" * 72)
CASES_HK = [
    ("09:30", bj(2026, 12, 7, 9, 30), "TRADING", "MORNING"),
    ("11:59", bj(2026, 12, 7, 11, 59), "TRADING", "MORNING"),
    ("12:00", bj(2026, 12, 7, 12, 0), "CLOSED", "BREAK"),
    ("13:00", bj(2026, 12, 7, 13, 0), "TRADING", "AFTERNOON"),
    ("15:59", bj(2026, 12, 7, 15, 59), "TRADING", "AFTERNOON"),
    ("16:00", bj(2026, 12, 7, 16, 0), "CLOSED", "AFTER_CLOSE"),
]
for label, now, st, ph in CASES_HK:
    s = SS.market_session("HK", now)
    check(f"港股 {label} → {st}/{ph}", s["status"] == st and s["phase"] == ph,
          f"实际 {s['status']}/{s['phase']}")

print("\n" + "=" * 72)
print("D. 跨时区与夏令时（美股按纽约本地时间判断）")
print("=" * 72)
# 冬令时 EST = UTC-5：北京时间 22:30 = 纽约 09:30
s = SS.market_session("US", bj(2026, 1, 5, 22, 30))
check("冬令时 北京 22:30 = 纽约 09:30 → TRADING",
      s["is_trading"] and s["local_now"].endswith("09:30:00"), f"纽约 {s['local_now']}")
check("冬令时 last_trading_day = 当天（已开盘）",
      s["last_trading_day"] == "2026-01-05", s["last_trading_day"])
check("冬令时 next_open = 次日纽约 09:30 / 北京 22:30（差 13 小时）",
      s["next_open"] == "2026-01-06 09:30:00" and s["next_open_bj"] == "2026-01-06 22:30:00",
      f"{s['next_open']} / {s['next_open_bj']}")
# 夏令时 EDT = UTC-4：北京时间 21:30 = 纽约 09:30
s = SS.market_session("US", bj(2026, 7, 1, 21, 30))
check("夏令时 北京 21:30 = 纽约 09:30 → TRADING",
      s["is_trading"] and s["local_now"].endswith("09:30:00"), f"纽约 {s['local_now']}")
check("夏令时 next_open = 次日纽约 09:30 / 北京 21:30（差 12 小时）",
      s["next_open"] == "2026-07-02 09:30:00" and s["next_open_bj"] == "2026-07-02 21:30:00",
      f"{s['next_open']} / {s['next_open_bj']}")
# 同一北京时间在夏/冬令时对应不同纽约时刻
s_w = SS.market_session("US", bj(2026, 1, 5, 21, 30))
s_s = SS.market_session("US", bj(2026, 7, 1, 21, 30))
check("同一北京时间 21:30 冬令时=盘前 / 夏令时=开盘",
      s_w["phase"] == "PRE_OPEN" and s_s["phase"] == "MORNING",
      f"冬 {s_w['phase']} / 夏 {s_s['phase']}")
# 伦敦
s = SS.market_session("UK", bj(2026, 12, 7, 16, 30))
check("伦敦 北京 16:30 = 伦敦 08:30 → TRADING", s["is_trading"], f"伦敦 {s['local_now']}")
s = SS.market_session("JP", bj(2026, 12, 7, 10, 45))
check("东京 北京 10:45 = 东京 11:45 → 午休 BREAK", s["phase"] == "BREAK", f"{s['phase']}")

print("\n" + "=" * 72)
print("E. 周末（无日历数据 → 工作日降级 + 未校验标记）")
print("=" * 72)
clean_calendar()
s = SS.market_session("A", bj(2026, 12, 5, 10, 0))  # 周六
check("周六 → CLOSED/WEEKEND", s["status"] == "CLOSED" and s["phase"] == "WEEKEND",
      f"{s['status']}/{s['phase']}")
check("周六 last_trading_day = 12-04（周五）", s["last_trading_day"] == "2026-12-04",
      s["last_trading_day"])
check("周六 next_open = 12-07 09:30", s["next_open"] == "2026-12-07 09:30:00", s["next_open"])
check("无日历数据 → calendar_verified=False", s["calendar_verified"] is False)
check("无日历数据 → calendar_source=weekday_fallback",
      s["calendar_source"] == "weekday_fallback", s["calendar_source"])

s = SS.market_session("A", bj(2026, 12, 7, 8, 0))  # 周一盘前
check("周一盘前 last_trading_day = 12-04", s["last_trading_day"] == "2026-12-04",
      s["last_trading_day"])
check("周一盘前 next_open = 当天 09:30", s["next_open"] == "2026-12-07 09:30:00", s["next_open"])

s = SS.market_session("A", bj(2026, 12, 7, 16, 0))  # 周一盘后
check("周一盘后 last_trading_day = 当天", s["last_trading_day"] == "2026-12-07",
      s["last_trading_day"])
check("周一盘后 next_open = 12-08 09:30", s["next_open"] == "2026-12-08 09:30:00", s["next_open"])

print("\n" + "=" * 72)
print("F. 交易日历（DB 有数据时：节假日识别 + 校验标记）")
print("=" * 72)
if HAS_DB:
    D.init_db()
    clean_calendar()
    rows = []
    d0 = date(2026, 12, 1)
    for i in range(31):
        d = d0 + timedelta(days=i)
        rows.append({"date": d.isoformat(), "is_trading_day": 1 if d.weekday() < 5 else 0})
    n = D.upsert_calendar("A", rows)
    check("写入 12 月日历", n == 31, f"{n} 行")
    # 把 2026-12-08（周二）改成休市
    D.upsert_calendar("A", [{"date": "2026-12-08", "is_trading_day": 0, "note": "测试休市"}])
    SS.clear_calendar_cache()

    s = SS.market_session("A", bj(2026, 12, 8, 10, 0))
    check("日历标记休市 → HOLIDAY", s["status"] == "HOLIDAY" and s["phase"] == "HOLIDAY",
          f"{s['status']}/{s['phase']}")
    check("休市日 calendar_verified=True", s["calendar_verified"] is True)
    check("休市日 calendar_source=db", s["calendar_source"] == "db", s["calendar_source"])
    check("休市日 last_trading_day = 12-07", s["last_trading_day"] == "2026-12-07",
          s["last_trading_day"])
    check("休市日 next_open = 12-09 09:30", s["next_open"] == "2026-12-09 09:30:00", s["next_open"])

    check("DAO next_trading_day(12-08) = 12-09",
          D.next_trading_day("A", "2026-12-08") == "2026-12-09",
          str(D.next_trading_day("A", "2026-12-08")))
    check("DAO prev_trading_day(12-08) = 12-07",
          D.prev_trading_day("A", "2026-12-08") == "2026-12-07",
          str(D.prev_trading_day("A", "2026-12-08")))
    check("DAO prev_trading_day(12-07) = 12-04（跨周末）",
          D.prev_trading_day("A", "2026-12-07") == "2026-12-04",
          str(D.prev_trading_day("A", "2026-12-07")))
    check("DAO is_trading_day(12-08) = False", D.is_trading_day("A", "2026-12-08") is False)
    check("DAO is_trading_day(12-07) = True", D.is_trading_day("A", "2026-12-07") is True)
    check("DAO is_trading_day(2027-01-01) = None（无记录）",
          D.is_trading_day("A", "2027-01-01") is None)
    check("DAO next_trading_day(2027-01-01) = None（不兜底）",
          D.next_trading_day("A", "2027-01-01") is None)

    # 缓存生效：改库不清缓存应读到旧值
    D.upsert_calendar("A", [{"date": "2026-12-09", "is_trading_day": 0, "note": "缓存测试"}])
    s_cached = SS.market_session("A", bj(2026, 12, 8, 10, 0))
    check("日历 5 分钟缓存生效（未清缓存读到旧值）",
          s_cached["next_open"] == "2026-12-09 09:30:00", s_cached["next_open"])
    SS.clear_calendar_cache()
    s_fresh = SS.market_session("A", bj(2026, 12, 8, 10, 0))
    check("clear_calendar_cache 后读到新值（next_open = 12-10）",
          s_fresh["next_open"] == "2026-12-10 09:30:00", s_fresh["next_open"])

    clean_calendar()
    check("清理测试日历", D.is_trading_day("A", "2026-12-08") is None)
else:
    print("   （跳过：未设置 DB_HOST）")

print("\n" + "=" * 72)
print("G. any_trading / quote_ttl")
print("=" * 72)
clean_calendar()
check("A股盘中 any_trading(A,HK) = True",
      SS.any_trading(["A", "HK"], bj(2026, 12, 7, 10, 0)) is True)
check("A股盘后+港股盘后 = False",
      SS.any_trading(["A", "HK"], bj(2026, 12, 7, 16, 30)) is False)
check("A股午休（港股也午休）= False",
      SS.any_trading(["A", "HK"], bj(2026, 12, 7, 12, 30)) is False)
check("A股盘后但美股盘中 = True",
      SS.any_trading(["A", "US"], bj(2026, 12, 7, 22, 30)) is True)
check("quote_ttl 盘中 = 3s",
      SS.quote_ttl(["A", "HK"], bj(2026, 12, 7, 10, 0)) == C.QUOTE_CACHE_TTL)
check("quote_ttl 休市 = 30s",
      SS.quote_ttl(["A", "HK"], bj(2026, 12, 7, 20, 0)) == C.QUOTE_CACHE_TTL_IDLE)
check("未知市场被忽略不抛错",
      SS.any_trading(["A", "MARS"], bj(2026, 12, 7, 10, 0)) is True)

print("\n" + "=" * 72)
print("H. 市场/区域键归一")
print("=" * 72)
check("expand_markets(['a_shares','hk']) = [A,HK]",
      SS.expand_markets(["a_shares", "hk"]) == ["A", "HK"])
check("expand_markets(['asia']) = [JP,KR,SG,IN]",
      SS.expand_markets(["asia"]) == ["JP", "KR", "SG", "IN"])
check("expand_markets(['europe']) = [UK,DE,FR]",
      SS.expand_markets(["europe"]) == ["UK", "DE", "FR"])
check("expand_markets 去重保序",
      SS.expand_markets(["A", "SH", "a_shares", "HK"]) == ["A", "HK"])
try:
    SS.normalize_market("MARS")
    check("未知市场抛 ValueError", False)
except ValueError:
    check("未知市场抛 ValueError", True)

print("\n" + "=" * 72)
print("I. sessions_snapshot 结构")
print("=" * 72)
snap = SS.sessions_snapshot(["A", "HK", "US"], bj(2026, 12, 7, 22, 30))
check("返回 3 个市场", len(snap["markets"]) == 3)
check("含 any_trading / trading_markets / recommended_ttl",
      all(k in snap for k in ("any_trading", "trading_markets", "recommended_ttl")))
check("trading_markets 仅含 US", snap["trading_markets"] == ["US"], str(snap["trading_markets"]))
check("recommended_ttl = 3s", snap["recommended_ttl"] == C.QUOTE_CACHE_TTL)
check("无日历数据 → 整体 calendar_verified=False", snap["calendar_verified"] is False)
m = snap["markets"][0]
check("单市场字段完整",
      all(k in m for k in ("market", "label", "tz", "status", "phase", "is_trading",
                           "local_now", "local_now_bj", "last_trading_day", "next_open",
                           "next_open_bj", "sessions", "calendar_verified",
                           "calendar_source")))
check("sessions 为 [[start,end]]", m["sessions"] == [["09:30", "11:30"], ["13:00", "15:00"]],
      str(m["sessions"]))

print("\n" + "=" * 72)
print("J. /api/market/sessions 端点")
print("=" * 72)
if HAS_DB:
    from app import create_app
    app = create_app()
    c = app.test_client()
    r = c.get("/api/market/sessions")
    check("匿名 GET → 401", r.status_code == 401, f"实际 {r.status_code}")
    r = c.post("/api/login", json={"username": "admin", "password": os.environ["SF_ADMIN_PASSWORD"]})
    check("登录 → 200", r.status_code == 200, f"实际 {r.status_code}")
    r = c.get("/api/market/sessions")
    check("登录后 GET → 200", r.status_code == 200, f"实际 {r.status_code}")
    j = r.get_json() or {}
    check("默认返回 A/HK/US", [m["market"] for m in j.get("markets", [])] == ["A", "HK", "US"],
          str([m["market"] for m in j.get("markets", [])]))
    r = c.get("/api/market/sessions?markets=asia,europe")
    j = r.get_json() or {}
    check("区域键展开 asia+europe = 7 个市场", len(j.get("markets", [])) == 7,
          str([m["market"] for m in j.get("markets", [])]))
    r = c.get("/api/market/sessions?markets=MARS")
    j = r.get_json() or {}
    check("全未知市场 → 空列表不 500", r.status_code == 200 and j.get("markets") == [],
          f"{r.status_code} {j.get('markets')}")
    # 行情接口仍正常（TTL 自适应已接入）
    r = c.get("/api/indices")
    check("GET /api/indices → 200（TTL 自适应未破坏）", r.status_code == 200, f"实际 {r.status_code}")
    ij = r.get_json() or {}
    check("/api/indices 返回 ttl 字段", "ttl" in ij, str(list(ij.keys()))[:80])
else:
    print("   （跳过：未设置 DB_HOST）")

print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print("全部通过：时段边界、跨时区/夏令时、周末、日历降级与校验、DAO、TTL、API 均正常。")
print("=" * 72)
