#!/usr/bin/env python3
"""验证 P0-3 预测对账结算（services/settle.py）

覆盖：
A. 目标日未到 → 不结算（cleared by can_settle）
B. 目标日=今天但尚未收盘 → 不结算（盘中价不能当收盘价）
C. 目标日=今天且已收盘 → 用实时快照结算（monkeypatch fetch_quotes_batch，不打外网）
D. 目标日已过期 + 库内有日线且「前一交易日 == 预测生成日」→ 日线补结算，
   pct 按相邻两日收盘比值算、result_date 记目标日本身
E. 目标日已过期 + 日线缺失（klines 未覆盖）→ 不结算，跳过原因可读
F. 目标日已过期 + 前一交易日 ≠ 生成日 → 不结算（口径前提不成立，绝不硬算）
G. 幂等：同一批再跑一次不重复写、不覆盖已有结果
H. 方向判定：看涨/看跌/震荡三态在日线路径上分别正确

为什么必须有日线补结算这条路径：
    `session.can_settle()` 对"过期目标日"一律拒绝（避免用当前价冒充目标日收盘价）。
    但 pipeline 停摆几天后，那些预测就**永久**卡在未对账 —— 2026-12-11 实测 1645 条
    100% `hit IS NULL`，命中率恒为 0 样本。补的这条路径用库内日线算"目标日 vs 前一
    交易日"涨跌幅，用比值而非跨口径相除（klines 是后复权，price_at_pred 是不复权实时价）。

用法：
    DB_HOST=mysql DB_PORT=3306 DB_USER=zstock DB_PASSWORD=*** DB_NAME=zstock_test \
    SF_NEWS_SCHEDULER=0 python deploy/test/verify_settle.py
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
from _guard import require_test_db  # noqa: E402
from services import settle as ST  # noqa: E402
from services import session as SS  # noqa: E402
from services import providers as S  # noqa: E402

HAS_DB = bool(os.environ.get("DB_HOST"))
if HAS_DB:
    D.init_db()

PASS, FAIL = [], []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  [{extra}]" if extra and not cond else ""))
    (PASS if cond else FAIL).append(label)


def bj(y, mo, d, h=22, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ZoneInfo("Asia/Shanghai"))


def clean():
    require_test_db("deploy/test/verify_settle.py")
    with D.get_conn() as conn:
        for t in ("predictions", "runs", "klines", "market_calendar", "task_logs"):
            D._exec(conn, f"DELETE FROM `{t}`")
    SS.clear_calendar_cache()


def seed_calendar(market="A", d0=date(2026, 12, 1), days=40):
    rows = [{"date": (d0 + timedelta(days=i)).isoformat(),
             "is_trading_day": 1 if (d0 + timedelta(days=i)).weekday() < 5 else 0}
            for i in range(days)]
    D.upsert_calendar(market, rows)
    if market == "A":
        D.upsert_calendar("HK", rows)
    SS.clear_calendar_cache()


def seed_pred(run_id, code, market, direction, price, target_date, created,
              name="测试"):
    """直接插 predictions 行（save_run 会用 meta.target_date 兜底，模拟不出来）"""
    with D.get_conn() as conn:
        cur = D._exec(conn, """INSERT INTO predictions
            (run_id, code, market, name, direction, confidence, price_at_pred,
             created_at, target_date, run_type)
            VALUES (%s,%s,%s,%s,%s,'中',%s,%s,%s,'scheduled')""",
                      (run_id, code, market, name, direction, price, created, target_date))
        return cur.lastrowid


def seed_klines(code, market, pairs, fq="hfq"):
    rows = [{"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1000.0}
            for d, c in pairs]
    D.upsert_klines(code, market, rows, fq_type=fq)


def results(code):
    with D.get_conn() as conn:
        return D._rows(D._exec(conn,
            "SELECT result_pct, hit, result_date FROM predictions WHERE code=%s",
            (code,)))


print("=" * 72)
print("A. 目标日未到 → 不结算")
print("=" * 72)
if HAS_DB:
    clean()
    seed_calendar()
    seed_pred("20261210_220000", "600001", "SH", "看涨", 100.0, "2026-12-20",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 11, 22))
    check("未结算（result_pct 仍为空）", results("600001")[0]["result_pct"] is None)
    check("跳过原因为「目标日未到」",
          any("目标日未到" in k for k in r["skip_reasons"]), str(r["skip_reasons"]))
    check("写库 0 条", r["filled"] == 0, str(r["filled"]))

    print()
    print("=" * 72)
    print("B. 目标日=今天但盘中 → 不结算")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_pred("20261210_220000", "600002", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 11, 10, 30))     # 盘中
    check("盘中不结算", results("600002")[0]["result_pct"] is None)
    check("跳过原因含「尚未收盘」",
          any("尚未收盘" in k for k in r["skip_reasons"]), str(r["skip_reasons"]))

    print()
    print("=" * 72)
    print("C. 目标日=今天且已收盘 → 实时快照结算")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_pred("20261210_220000", "600003", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    orig = S.fetch_quotes_batch
    S.fetch_quotes_batch = lambda pairs: {c: {"price": 103.0} for _m, c in pairs}
    try:
        r = ST.run_settle(now=bj(2026, 12, 11, 16, 0))   # 收盘后
    finally:
        S.fetch_quotes_batch = orig
    row = results("600003")[0]
    check("已结算", row["result_pct"] is not None)
    check("涨跌幅 +3.0%", row["result_pct"] == 3.0, str(row["result_pct"]))
    check("看涨且上涨 → hit=1", row["hit"] == 1, str(row["hit"]))
    check("result_date = 今天", str(row["result_date"])[:10] == "2026-12-11",
          str(row["result_date"]))
    check("写库 1 条", r["filled"] == 1, str(r["filled"]))

    print()
    print("=" * 72)
    print("D. 目标日已过期 + 日线可用且前一交易日==生成日 → 日线补结算")
    print("=" * 72)
    clean()
    seed_calendar()
    # 生成日 12-10（周四）收盘 100 → 目标日 12-11（周五）收盘 110
    seed_klines("600004", "SH", [("2026-12-09", 98.0), ("2026-12-10", 100.0),
                                 ("2026-12-11", 110.0)])
    seed_pred("20261210_220000", "600004", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 15, 10))         # 3 天后才结算（已过期）
    row = results("600004")[0]
    check("过期预测被日线补结算", row["result_pct"] is not None, str(r["skip_reasons"]))
    check("涨跌幅 +10.0%（110/100-1）", row["result_pct"] == 10.0, str(row["result_pct"]))
    check("看涨 → hit=1", row["hit"] == 1, str(row["hit"]))
    check("result_date = 目标日（口径自证）",
          str(row["result_date"])[:10] == "2026-12-11", str(row["result_date"]))
    check("kline_filled 计数 = 1", r.get("kline_filled") == 1, str(r.get("kline_filled")))

    print()
    print("=" * 72)
    print("E. 目标日已过期 + 日线缺失 → 不结算（不猜）")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_pred("20261210_220000", "600005", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 15, 10))
    check("无日线不结算", results("600005")[0]["result_pct"] is None)
    check("跳过原因含「日线补不了」",
          any("日线补不了" in k for k in r["skip_reasons"]), str(r["skip_reasons"]))
    check("跳过原因含「klines 未覆盖」",
          any("klines 未覆盖" in k for k in r["skip_reasons"]), str(r["skip_reasons"]))

    print()
    print("=" * 72)
    print("F. 目标日已过期 + 前一交易日 ≠ 生成日 → 不结算（口径前提不成立）")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_klines("600006", "SH", [("2026-12-04", 90.0), ("2026-12-07", 95.0),
                                 ("2026-12-11", 110.0)])
    # 生成日写 12-10，但日线里目标日(12-11)的前一交易日是 12-07 → 口径对不上
    seed_pred("20261210_220000", "600006", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 15, 10))
    check("口径不符不结算", results("600006")[0]["result_pct"] is None)
    check("跳过原因说明前一交易日不符",
          any("前一交易日" in k for k in r["skip_reasons"]), str(r["skip_reasons"]))

    print()
    print("=" * 72)
    print("G. 幂等：再跑一次不重复写、不改已有结果")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_klines("600007", "SH", [("2026-12-10", 100.0), ("2026-12-11", 95.0)])
    seed_pred("20261210_220000", "600007", "SH", "看跌", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r1 = ST.run_settle(now=bj(2026, 12, 15, 10))
    row1 = results("600007")[0]
    r2 = ST.run_settle(now=bj(2026, 12, 15, 11))
    row2 = results("600007")[0]
    check("首次结算写入 -5.0%", row1["result_pct"] == -5.0, str(row1["result_pct"]))
    check("看跌且下跌 → hit=1", row1["hit"] == 1, str(row1["hit"]))
    check("第二次不重复写（填库 0）", r2["filled"] == 0, f"{r1['filled']}/{r2['filled']}")
    check("结果未被覆盖", row1["result_pct"] == row2["result_pct"],
          f"{row1['result_pct']} vs {row2['result_pct']}")

    print()
    print("=" * 72)
    print("H. 方向判定三态（日线路径）")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_klines("600008", "SH", [("2026-12-10", 100.0), ("2026-12-11", 100.3)])
    seed_klines("600009", "SH", [("2026-12-10", 100.0), ("2026-12-11", 100.3)])
    seed_klines("600010", "SH", [("2026-12-10", 100.0), ("2026-12-11", 105.0)])
    seed_pred("20261210_220000", "600008", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    seed_pred("20261210_220000", "600009", "SH", "震荡", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    seed_pred("20261210_220000", "600010", "SH", "震荡", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    ST.run_settle(now=bj(2026, 12, 15, 10))
    check("看涨 +0.3% → hit=1", results("600008")[0]["hit"] == 1,
          str(results("600008")[0]))
    check("震荡 +0.3%（小于阈值 1.0%）→ hit=1", results("600009")[0]["hit"] == 1,
          str(results("600009")[0]))
    check("震荡 +5.0% → hit=0", results("600010")[0]["hit"] == 0,
          str(results("600010")[0]))

    print()
    print("=" * 72)
    print("I. dry-run 不写库")
    print("=" * 72)
    clean()
    seed_calendar()
    seed_klines("600011", "SH", [("2026-12-10", 100.0), ("2026-12-11", 108.0)])
    seed_pred("20261210_220000", "600011", "SH", "看涨", 100.0, "2026-12-11",
              "2026-12-10 22:00:00")
    r = ST.run_settle(now=bj(2026, 12, 15, 10), dry_run=True)
    check("dry-run 报告可结算 1 条", r["checked"] == 1, str(r["checked"]))
    check("dry-run 写库 0 条", r["filled"] == 0, str(r["filled"]))
    check("dry-run 后 result_pct 仍为空", results("600011")[0]["result_pct"] is None)
    clean()
else:
    print("   （跳过：未设置 DB_HOST）")

print()
print("=" * 72)
if FAIL:
    print(f"失败 {len(FAIL)} 项：")
    for f in FAIL:
        print("  ✗ " + f)
    sys.exit(1)
print(f"全部通过：{len(PASS)} 项（实时结算 / 日线补结算 / 口径前提 / 幂等 / 三态方向）")
print("=" * 72)
