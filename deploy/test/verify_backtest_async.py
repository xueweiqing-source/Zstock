#!/usr/bin/env python3
"""M3 异步回测验收脚本（worker + 队列 + 执行器 + API）

覆盖：
A. 队列 DAO：create / claim / 并发不抢同一任务（SKIP LOCKED）/ 进度 / 状态机 /
   requeue_stale 自愈（只收老任务）/ 列表过滤 / 删除级联
B. 执行器单标的：ma / rsi 成功路径、指标结构完整、inf-nan 清洗、calmar 回撤 0 给 None、
   进度回调、K 线不足、ma 参数非法、未知策略、未知 type、缺 universe
C. pred 策略「假成功」守卫：无预测记录报错、信号全落最后一根 K 线报错
   （这是本轮修的核心缺陷：库里只有一天预测时，回测会给出"0 笔交易 0% 收益"的假结论）
D. 全池组合口径：只按「有可成交信号」的标的等权分配资金
   （否则 279 只里 274 只僵尸标的各占 1/279，组合收益被稀释到 0.01% 看不出策略好坏）；
   per_stock.n_signals < n_preds；组合 n_trades 汇总自各 sleeve 而非留 0
E. worker：_ProgressWriter 节流与 99 上限、run_one 成功/失败落 status+error、heartbeat 写 task_logs
F. API：登录/CSRF/参数校验各错误分支/201/队列满 429/404/409/compare/​/api/tasks 白名单与限流

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_backtest_async.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_backtest_async.py")

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def raises(fn, exc=ValueError):
    """执行 fn，返回 (是否抛了指定异常, 异常文本)。"""
    try:
        fn()
    except exc as e:
        return True, str(e)
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    return False, ""


# ---------------------------------------------------------------- 合成夹具
# 全部在测试库内自造：2 只标的 × 120 根确定走势的 K 线 + 可控历史预测。
# 不依赖真实行情，所以断言的数值是确定的，不受市场变动影响。
FIX = [("600001", "SH"), ("600002", "SH")]
N_BARS = 120
BASE_DATE = "2026-01-05"
RUN_ID_PREFIX = "VERIFY_BT_"


def trading_dates(n, start=BASE_DATE):
    """造 n 个连续「工作日」日期串（回测引擎不校验交易日历，工作日足够）。"""
    import datetime as dt
    d = dt.date.fromisoformat(start)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def seed(D):
    """造 K 线与预测，返回 {code: [dates]}。

    走势用确定性正弦（周期 30 根、振幅 25%）：120 根里 4 个完整涨跌周期，
    MA 会多次金叉死叉、RSI 会在超买超卖区之间来回——这样测试才有意义。
    单边上涨走势只会让 MA 全程持仓、一笔都不平仓（n_trades=0），
    那是测试夹具的缺陷，不是策略的问题。
    """
    import math as _m
    dates = trading_dates(N_BARS)
    with D.get_conn() as conn:
        cur = conn.cursor()
        for code, market in FIX:
            cur.execute("DELETE FROM klines WHERE code=%s AND market=%s", (code, market))
            rows = []
            for i, d in enumerate(dates):
                px = round(10.0 * (1 + 0.25 * _m.sin(2 * _m.pi * i / 30.0)), 4)
                rows.append((code, market, d, px, px, px, px, 100000))
            cur.executemany("""INSERT INTO klines
                (code, market, date, open, high, low, close, volume)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", rows)

        cur.execute("DELETE FROM predictions WHERE run_id LIKE %s", (RUN_ID_PREFIX + "%",))
    return {code: dates for code, _ in FIX}


def seed_preds(D, dates_map, spec, batch="p"):
    """spec: [(code, market, 索引, direction)]，created_at=该日收盘后，target=下一交易日。

    batch 用于区分多轮造数：predictions 的唯一键是 (run_id, code, market)，
    同一批内 i 递增即可，跨批必须换前缀，否则主键冲突。
    """
    with D.get_conn() as conn:
        cur = conn.cursor()
        for i, (code, market, idx, direction) in enumerate(spec):
            ds = dates_map[code]
            nxt = ds[idx + 1] if idx + 1 < len(ds) else None   # 末根没有"下一交易日"
            cur.execute("""INSERT INTO predictions
                (run_id, code, market, name, direction, confidence, created_at,
                 target_date, run_type)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'backfill')""",
                (f"{RUN_ID_PREFIX}{batch}_{code}_{i}", code, market, code, direction, "中",
                 f"{ds[idx]} 18:00:00", nxt))


def clear_preds(D):
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM predictions WHERE run_id LIKE %s", (RUN_ID_PREFIX + "%",))


def clean(D):
    """清掉本脚本造的一切数据，避免污染测试库。"""
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM klines WHERE code IN (%s,%s)", (FIX[0][0], FIX[1][0]))
        cur.execute("DELETE FROM predictions WHERE run_id LIKE %s", (RUN_ID_PREFIX + "%",))
        cur.execute("DELETE FROM bt_runs")
        # 手动重跑限流以 task_logs 落库时间判定（不再靠进程内存），
        # 不清掉上轮的 manual_* 记录，本轮首次触发就会被 429。
        cur.execute("DELETE FROM task_logs WHERE task_name LIKE %s", ("manual\\_%",))


def main() -> int:  # noqa: PLR0915
    import db as D

    D.init_db()
    clean(D)
    dates_map = seed(D)
    n_bars = len(dates_map[FIX[0][0]])

    # ==========================================================
    print("\nA. 队列 DAO（bt_runs 状态机 / SKIP LOCKED / 自愈）")
    # ==========================================================
    rid1 = D.create_bt_run({"name": "A-single", "type": "single", "strategy": "ma",
                            "universe": {"code": "600001", "market": "SH"},
                            "params": {"fast": 3, "slow": 8}})
    check("create_bt_run 返回 id", isinstance(rid1, int) and rid1 > 0, str(rid1))
    run = D.get_bt_run(rid1)
    check("初始 status=pending", run and run["status"] == "pending", str(run and run["status"]))
    check("universe_json 已序列化", "600001" in (run.get("universe_json") or ""), str(run))

    rid2 = D.create_bt_run({"name": "A-single-2", "type": "single", "strategy": "ma",
                            "universe": {"code": "600002", "market": "SH"},
                            "params": {"fast": 3, "slow": 8}})
    got = D.claim_next_bt_run()
    check("claim 拿到最早排队的任务", got and got["id"] == rid1, str(got and got["id"]))
    check("claim 后 status=running", (D.get_bt_run(rid1) or {}).get("status") == "running")
    got2 = D.claim_next_bt_run()
    check("再次 claim 拿到下一个而非同一条", got2 and got2["id"] == rid2,
          str(got2 and got2["id"]))
    check("claim 不会把 running 的再派一次", D.claim_next_bt_run() is None)

    D.update_bt_progress(rid1, 42.5)
    check("update_bt_progress 落库", abs(float((D.get_bt_run(rid1) or {}).get("progress") or 0)
                                        - 42.5) < 0.01)
    D.finish_bt_run(rid1, "succeeded", duration_sec=1.25)
    r1 = D.get_bt_run(rid1)
    check("finish_bt_run 置 succeeded", r1["status"] == "succeeded", str(r1["status"]))
    check("finish 时进度补到 100", float(r1["progress"] or 0) == 100.0, str(r1["progress"]))
    check("duration_sec 落库", float(r1["duration_sec"] or 0) == 1.25, str(r1.get("duration_sec")))

    # 自愈：把 rid2 伪造成 90 分钟前开始
    with D.get_conn() as conn:
        D._exec(conn, "UPDATE bt_runs SET started_at=NOW() - INTERVAL 90 MINUTE WHERE id=%s",
                (rid2,))
    n = D.requeue_stale_bt_runs(30)
    check("requeue_stale 收回超时 running 任务", n >= 1, str(n))
    check("超时任务回到 pending", (D.get_bt_run(rid2) or {}).get("status") == "pending",
          str((D.get_bt_run(rid2) or {}).get("status")))
    check("requeue 保留超时原因供排查",
          "重新排队" in ((D.get_bt_run(rid2) or {}).get("error") or ""),
          str((D.get_bt_run(rid2) or {}).get("error")))

    rid3 = D.create_bt_run({"name": "A-fresh", "type": "single", "strategy": "ma",
                            "universe": {"code": "600001", "market": "SH"}, "params": {}})
    with D.get_conn() as conn:
        D._exec(conn, "UPDATE bt_runs SET status='running', started_at=NOW() WHERE id=%s", (rid3,))
    before = (D.get_bt_run(rid3) or {}).get("status")
    D.requeue_stale_bt_runs(30)
    check("requeue 不动刚开跑的 running 任务",
          (D.get_bt_run(rid3) or {}).get("status") == before == "running")

    lst = D.list_bt_runs(status="succeeded")
    check("list_bt_runs 按 status 过滤",
          all(x["status"] == "succeeded" for x in lst["items"]) and lst["total"] >= 1, str(lst["total"]))
    lst_type = D.list_bt_runs(type_="single")
    check("list_bt_runs 按 type 过滤", all(x["type"] == "single" for x in lst_type["items"]))
    check("get_bt_run 不存在返回 None", D.get_bt_run(999999) is None)

    # 级联删除
    D.save_bt_result(rid3, {"total_return_pct": 1.0}, [{"date": "2026-01-05", "equity": 1.0}],
                     [], [])
    D.delete_bt_run(rid3)
    with D.get_conn() as conn:
        left = D._rows(D._exec(conn, "SELECT COUNT(*) n FROM bt_equity WHERE run_id=%s", (rid3,)))[0]["n"]
    check("delete_bt_run 级联清子表", int(left or 0) == 0, str(left))

    # ==========================================================
    print("\nB. 执行器：单标的成功路径与参数校验")
    # ==========================================================
    from services import backtest_runner as R

    base = {"name": "B-ma", "type": "single", "strategy": "ma",
            "universe_json": '{"code":"600001","market":"SH"}',
            "params_json": '{"fast":3,"slow":8}', "init_cash": 1000000,
            "commission": 0.0003, "stamp_tax": 0.0005, "slippage_bps": 0,
            "stop_loss_pct": 0, "start_date": "", "end_date": ""}
    pct_seen = []
    res = R.execute(dict(base), progress=pct_seen.append)
    check("execute single 返回四类结果",
          all(k in res for k in ("metrics", "equity", "trades", "per_stock", "meta")), str(list(res)))
    check("equity 点数 == K 线根数", len(res["equity"]) == n_bars,
          f'{len(res["equity"])}/{n_bars}')
    check("ma 产生交易", res and (res["metrics"]["n_trades"] or 0) > 0, str(res["metrics"]["n_trades"]))
    check("有进度回调且递增", bool(pct_seen) and pct_seen == sorted(pct_seen), str(pct_seen))
    check("meta 带 bars", res["meta"].get("bars") == n_bars, str(res["meta"].get("bars")))
    check("单标的 per_stock 为空", res["per_stock"] == [])
    for k in ("total_return_pct", "max_drawdown_pct", "sharpe", "calmar", "buy_hold_pct"):
        check(f"metrics 含 {k}", k in res["metrics"])

    rs = R.execute({**base, "strategy": "rsi", "params_json": '{"rsi_period":6,"rsi_low":40,"rsi_high":60}'})
    check("rsi 策略可跑通", len(rs["equity"]) == n_bars and rs["meta"]["label"].startswith("rsi"))

    ok, msg = raises(lambda: R.execute({**base, "start_date": "2026-06-30"}))
    check("K 线不足报错且提示回补", ok and "K 线" in msg, msg)

    ok, msg = raises(lambda: R.execute({**base, "params_json": '{"fast":20,"slow":5}'}))
    check("ma fast>=slow 报错", ok and "fast" in msg, msg)

    ok, msg = raises(lambda: R.execute({**base, "strategy": "boll"}))
    check("未知策略报错", ok and "未知策略" in msg, msg)

    ok, msg = raises(lambda: R.execute({**base, "type": "grid"}))
    check("未知回测类型报错", ok and "未知回测类型" in msg, msg)

    ok, msg = raises(lambda: R.execute({**base, "universe_json": "{}"}))
    check("缺 universe 报错", ok and "universe" in msg, msg)

    ok, msg = raises(lambda: R.execute({**base, "params_json": "not-json"}))
    check("非法 params_json 不崩（按空参数降级）", not ok, msg)

    # 指标清洗
    check("_safe(inf) -> None", R._safe(float("inf")) is None)
    check("_safe(nan) -> None", R._safe(float("nan")) is None)
    check("_safe(1.23456) 保留 4 位", R._safe(1.23456) == 1.2346, str(R._safe(1.23456)))
    check("_calmar 回撤 0 -> None", R._calmar(10.0, 0.0) is None)
    check("_calmar 负收益保留符号（-10/-20 = -0.5）",
          R._calmar(-10.0, -20.0) == -0.5, str(R._calmar(-10.0, -20.0)))
    check("_calmar 收益 None -> None", R._calmar(None, -20.0) is None)

    # ==========================================================
    print("\nC. pred 策略「假成功」守卫")
    # ==========================================================
    pred_run = {**base, "strategy": "pred", "params_json": "{}"}
    ok, msg = raises(lambda: R.execute(dict(pred_run)))
    check("无预测记录报错（不静默成功）", ok and "无预测记录" in msg, msg)

    # 只造「落在最后一根 K 线」的预测 → 必须报错，而不是返回 0 笔 0%
    last_idx = n_bars - 1
    seed_preds(D, dates_map, [(FIX[0][0], FIX[0][1], last_idx, "看涨")], batch="c1")
    ok, msg = raises(lambda: R.execute(dict(pred_run)))
    check("信号全落最后一根 → 报错", ok and "最后一根" in msg, msg)
    check("报错说明含补救建议", ok and ("预测历史" in msg or "pipeline" in msg), msg)

    from backtest import tradable_signals
    kl = D.get_klines(FIX[0][0], FIX[0][1])
    check("tradable_signals：末根信号记 0",
          tradable_signals(kl, [{"created_at": f"{dates_map[FIX[0][0]][-1]} 18:00:00",
                                 "direction": "看涨"}]) == 0)
    check("tradable_signals：中间信号记 1",
          tradable_signals(kl, [{"created_at": f"{dates_map[FIX[0][0]][10]} 18:00:00",
                                 "direction": "看涨"}]) == 1)
    check("tradable_signals：空预测记 0", tradable_signals(kl, []) == 0)

    # 中间位置的历史预测 → 可以成交
    clear_preds(D)
    seed_preds(D, dates_map, [(FIX[0][0], FIX[0][1], i, "看涨" if i % 3 else "看跌")
                             for i in range(10, 100, 10)], batch="c2")
    rp = R.execute(dict(pred_run))
    check("pred 策略有可成交信号时跑通", len(rp["equity"]) == n_bars)
    check("pred 产生交易", (rp["metrics"]["n_trades"] or 0) > 0, str(rp["metrics"]["n_trades"]))
    check("pred label 带预测条数", "条预测" in rp["meta"]["label"], rp["meta"]["label"])

    # ==========================================================
    print("\nD. 全池组合口径（只按有效标的等权）")
    # ==========================================================
    # 两只标的各造 9 条可成交信号 + 1 条落在最后一根 K 线的无效信号；
    # universe 就是 predictions 里出现过的标的，所以池子里恰好这 2 只
    last_idx = n_bars - 1
    clear_preds(D)
    # 方向必须交替：清一色「看涨」会一路持仓到结束、一笔都不平仓，
    # 那样 n_trades（只算已平仓）恒为 0，测不出组合汇总是否正确
    for code, market in FIX:
        seed_preds(D, dates_map,
                   [(code, market, i, "看涨" if n % 2 == 0 else "看跌")
                    for n, i in enumerate(range(10, 100, 10))]
                   + [(code, market, last_idx, "看涨")], batch="d")

    # 走完整链路（建任务 → worker 跑 → 结果落库），而不是直接调 execute——
    # 否则 bt_runs 里没有这行，per_stock 按 run_id 根本查不到
    import worker as W
    rid_pool = D.create_bt_run({"name": "D-pool", "type": "pool", "strategy": "pred",
                                "universe": {"mode": "all"}, "params": {},
                                "init_cash": 1000000, "commission": 0.0003,
                                "stamp_tax": 0.0005, "slippage_bps": 0, "stop_loss_pct": 0,
                                "start_date": None, "end_date": None})
    check("pool 任务经 worker 跑成功", W.run_one(D.get_bt_run(rid_pool)) is True,
          str((D.get_bt_run(rid_pool) or {}).get("error")))

    with D.get_conn() as conn:
        ps = D._rows(D._exec(conn, """
            SELECT code, n_preds, n_signals, n_trades FROM bt_per_stock
             WHERE run_id=%s""", (rid_pool,)))
    check("per_stock 落库 2 只", len(ps) == 2, str([r["code"] for r in ps]))
    check("n_preds 含落在末根的无效信号（9 有效 + 1 无效 = 10）",
          all(int(r["n_preds"] or 0) == 10 for r in ps), str([r["n_preds"] for r in ps]))
    check("n_signals 排除末根信号（9 条）",
          all(int(r["n_signals"] or 0) == 9 for r in ps), str([r["n_signals"] for r in ps]))
    check("per_stock.n_signals < n_preds",
          all(int(r["n_signals"] or 0) < int(r["n_preds"] or 0) for r in ps), str(ps))

    # 组合层 n_trades 必须是各 sleeve 汇总，不能是 0
    with D.get_conn() as conn:
        met = D._rows(D._exec(conn,
            "SELECT n_trades, win_rate_pct, total_return_pct FROM bt_metrics"
            " WHERE run_id=%s", (rid_pool,)))[0]
    sum_trades = sum(int(r["n_trades"] or 0) for r in ps)
    check("组合 n_trades = 各 sleeve 汇总（非 0）",
          int(met["n_trades"] or 0) == sum_trades and sum_trades > 0,
          f'{met["n_trades"]} vs {sum_trades}')
    check("组合胜率无定义时留 None（不编造）", met["win_rate_pct"] is None,
          str(met["win_rate_pct"]))
    check("组合收益是有限数（非 inf/nan）",
          met["total_return_pct"] is not None and abs(float(met["total_return_pct"])) < 1e6,
          str(met["total_return_pct"]))

    # 组合初始净值 = init_cash（sleeve 均分后加总必须回到本金）
    with D.get_conn() as conn:
        eq = D._rows(D._exec(conn, """
            SELECT equity FROM bt_equity WHERE run_id=%s
             ORDER BY `date` LIMIT 1""", (rid_pool,)))
    check("组合初始净值 == init_cash", bool(eq) and abs(float(eq[0]["equity"]) - 1000000) < 1,
          str(eq))

    # ==========================================================
    print("\nE. worker：进度节流 / 成功与失败落库 / 心跳")
    # ==========================================================
    import worker as W

    wr = D.create_bt_run({"name": "E-throttle", "type": "single", "strategy": "ma",
                          "universe": {"code": "600001", "market": "SH"},
                          "params": {"fast": 3, "slow": 8}})
    pw = W._ProgressWriter(wr)
    for p in (1, 2, 3, 3.5, 4, 5):
        pw(p)
    check("进度节流：小幅连续推进只写一次", pw.last_pct == 5, str(pw.last_pct))
    pw(100)
    check("进度上限 99（100 留给 finish）", pw.last_pct <= 99, str(pw.last_pct))

    W.heartbeat("running", "验收心跳")
    W.heartbeat("running", "验收心跳2")
    logs = D.list_task_logs("worker_heartbeat", limit=5)
    check("heartbeat 写 task_logs",
          any(x.get("task_name") == "worker_heartbeat" for x in (logs or [])),
          str(len(logs or [])))

    rid_ok = D.create_bt_run({"name": "E-ok", "type": "single", "strategy": "ma",
                              "universe": {"code": "600001", "market": "SH"},
                              "params": {"fast": 3, "slow": 8}})
    check("run_one 成功返回 True", W.run_one(D.get_bt_run(rid_ok)) is True)
    ro = D.get_bt_run(rid_ok)
    check("成功任务落 succeeded", ro["status"] == "succeeded", str(ro["status"]))
    check("成功任务无 error", not ro.get("error"))

    rid_bad = D.create_bt_run({"name": "E-bad", "type": "single", "strategy": "boll",
                               "universe": {"code": "600001", "market": "SH"}, "params": {}})
    check("run_one 失败返回 False", W.run_one(D.get_bt_run(rid_bad)) is False)
    rb = D.get_bt_run(rid_bad)
    check("失败任务落 failed", rb["status"] == "failed", str(rb["status"]))
    check("失败原因写进 error", "未知策略" in (rb.get("error") or ""), str(rb.get("error")))

    # ==========================================================
    print("\nF. API（/api/backtest/runs、/api/tasks）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    check("匿名访问 runs 401", cli.get("/api/backtest/runs").status_code == 401)
    r = cli.post("/api/login", json={"username": os.environ.get("SF_ADMIN_USER", "admin"),
                                     "password": os.environ["SF_ADMIN_PASSWORD"]})
    csrf = (r.get_json() or {}).get("csrf_token", "")
    check("登录成功", r.status_code == 200 and bool(csrf))
    H = {"X-CSRF-Token": csrf}

    r = cli.post("/api/backtest/runs", json={"type": "single", "strategy": "ma",
                                            "code": "600001", "market": "SH",
                                            "params": {"fast": 3, "slow": 8}})
    check("POST 无 CSRF 403", r.status_code == 403, str(r.status_code))

    bad_cases = [
        ({"type": "grid", "strategy": "ma", "code": "600001", "market": "SH"}, "type"),
        ({"type": "single", "strategy": "boll", "code": "600001", "market": "SH"}, "strategy"),
        ({"type": "single", "strategy": "ma", "market": "SH"}, "code"),
        ({"type": "single", "strategy": "ma", "code": "600001", "market": "SH",
          "params": {"fast": 20, "slow": 5}}, "fast"),
        ({"type": "single", "strategy": "rsi", "code": "600001", "market": "SH",
          "params": {"rsi_period": 1}}, "rsi"),
    ]
    for body, want in bad_cases:
        r = cli.post("/api/backtest/runs", json=body, headers=H)
        txt = r.get_data(as_text=True)
        check(f"POST 参数校验拒绝（{want}）", r.status_code == 400 and want in txt,
              f"{r.status_code} {txt[:120]}")

    r = cli.post("/api/backtest/runs", headers=H,
                 json={"type": "single", "strategy": "ma", "code": "600001", "market": "SH",
                       "params": {"fast": 3, "slow": 8}, "name": "API-覆盖"})
    body = r.get_json() or {}
    check("POST 合法请求 201", r.status_code == 201, str(r.status_code))
    new_id = body.get("id")
    check("POST 返回 queued/pending 状态", body.get("status") == "pending", str(body))

    # 队列满：MAX_ACTIVE_RUNS=5。先把前面遗留的 pending/running 清成终态，
    # 否则队列里已有的任务会让计数提前触顶，测不出"正好第 6 个被拒"
    with D.get_conn() as conn:
        D._exec(conn, "UPDATE bt_runs SET status='succeeded'"
                      " WHERE status IN ('pending','running')")
    for i in range(5):
        D.create_bt_run({"name": f"F-fill-{i}", "type": "single", "strategy": "ma",
                         "universe": {"code": "600001", "market": "SH"}, "params": {}})
    r = cli.post("/api/backtest/runs", headers=H,
                 json={"type": "single", "strategy": "ma", "code": "600001", "market": "SH"})
    check("活跃任务满 429", r.status_code == 429, f"{r.status_code} {r.get_data(as_text=True)[:100]}")

    r = cli.get("/api/backtest/runs")
    lb = r.get_json() or {}
    check("GET runs 200 且有 items/total", r.status_code == 200 and "items" in lb and "total" in lb)
    r = cli.get("/api/backtest/runs/999999")
    check("GET 不存在的 run 404", r.status_code == 404, str(r.status_code))

    r = cli.get(f"/api/backtest/runs/{rid_ok}")
    rb2 = r.get_json() or {}
    rb2 = rb2.get("run", rb2)
    check("GET run 详情含 params/universe",
          "params" in rb2 and "universe" in rb2, str(list(rb2))[:120])
    check("详情 params 已解析为对象",
          isinstance(rb2.get("params"), dict) and rb2["params"].get("fast") == 3,
          str(rb2.get("params")))

    for sub in ("equity", "trades", "per-stock"):
        r = cli.get(f"/api/backtest/runs/{rid_ok}/{sub}")
        check(f"GET {sub} 200", r.status_code == 200, str(r.status_code))
    r = cli.get(f"/api/backtest/runs/{rid_ok}/equity")
    eqb = r.get_json() or {}
    check("equity 返回点位", bool(eqb.get("items")), str(list(eqb))[:100])

    # running 状态不允许删
    rid_run = D.create_bt_run({"name": "F-running", "type": "single", "strategy": "ma",
                               "universe": {"code": "600001", "market": "SH"}, "params": {}})
    with D.get_conn() as conn:
        D._exec(conn, "UPDATE bt_runs SET status='running' WHERE id=%s", (rid_run,))
    r = cli.delete(f"/api/backtest/runs/{rid_run}", headers=H)
    check("DELETE running 409", r.status_code == 409, str(r.status_code))
    r = cli.delete(f"/api/backtest/runs/{new_id}", headers=H)
    check("DELETE 已完成任务 200", r.status_code == 200, str(r.status_code))
    check("DELETE 后查不到", D.get_bt_run(new_id) is None)

    # compare
    r = cli.post("/api/backtest/compare", headers=H, json={"run_ids": [rid_ok]})
    check("compare 少于 2 组 400", r.status_code == 400, str(r.status_code))
    r = cli.post("/api/backtest/compare", headers=H, json={"run_ids": [1, 2, 3, 4, 5, 6]})
    check("compare 多于 5 组 400", r.status_code == 400, str(r.status_code))

    ids = []
    for i in range(2):
        i2 = D.create_bt_run({"name": f"F-cmp-{i}", "type": "single", "strategy": "ma",
                              "universe": {"code": "600001", "market": "SH"},
                              "params": {"fast": (3 + i), "slow": (8 + i)}})
        D.save_bt_result(i2, {"total_return_pct": 1.0 + i, "n_trades": 3 + i},
                         [{"date": "2026-01-05", "equity": 1000000.0}], [], [])
        D.finish_bt_run(i2, "succeeded", duration_sec=1.0)
        ids.append(i2)
    r = cli.post("/api/backtest/compare", headers=H, json={"run_ids": ids})
    cb = r.get_json() or {}
    check("compare 2 组合法 200", r.status_code == 200, str(r.status_code))
    check("compare 返回 runs/equity/diffs 三段",
          all(k in cb for k in ("runs", "equity", "diffs")), str(list(cb))[:120])
    check("compare runs 带指标列",
          all("total_return_pct" in x for x in (cb.get("runs") or [])), str(cb.get("runs")))
    check("compare runs 已解析 params",
          all(isinstance(x.get("params"), dict) for x in (cb.get("runs") or [])))
    check("compare diffs 只列真正不同的字段",
          set(cb.get("diffs") or {}) == {"fast", "slow"}, str(list(cb.get("diffs") or {})))

    # /api/tasks
    r = cli.get("/api/tasks")
    tb = r.get_json() or {}
    check("GET /api/tasks 200", r.status_code == 200, str(r.status_code))
    check("tasks 含 logs / 队列 / 白名单",
          all(k in tb for k in ("logs", "backtest_queue", "whitelist")), str(list(tb))[:140])
    check("一：白名单含 run_pipeline",
          "run_pipeline" in (tb.get("whitelist") or []), str(tb.get("whitelist")))
    # §9.3 前端按 whitelist/tasks 渲染按钮：dao 类不能被过滤掉，否则漏按钮
    check("白名单含 dao 类 requeue_backtests",
          "requeue_backtests" in (tb.get("whitelist") or []), str(tb.get("whitelist")))
    check("tasks 元信息覆盖全部白名单",
          {x["name"] for x in (tb.get("tasks") or [])} == set(tb.get("whitelist") or []),
          str(tb.get("tasks"))[:160])
    check("tasks 每项带 label/kind/note",
          all(all(k in x for k in ("label", "kind", "note"))
              for x in (tb.get("tasks") or [])), str(tb.get("tasks"))[:160])
    check("kind 区分子进程与 dao",
          {x["name"]: x["kind"] for x in (tb.get("tasks") or [])}.get("requeue_backtests") == "dao"
          and {x["name"]: x["kind"] for x in (tb.get("tasks") or [])}.get("run_pipeline") == "subprocess",
          str(tb.get("tasks"))[:160])
    check("下发 cooldown_sec 供前端如实标注",
          tb.get("cooldown_sec") == 300, str(tb.get("cooldown_sec")))
    check("log_labels 覆盖实际写入的任务名",
          all(k in (tb.get("log_labels") or {})
              for k in ("pipeline", "worker_heartbeat", "backtest_run",
                        "sync_stock_master", "sync_calendar")),
          str(list(tb.get("log_labels") or {})))
    check("cooldown_left 为 dict", isinstance(tb.get("cooldown_left"), dict),
          str(tb.get("cooldown_left")))
    # 限流必须落库判定：gunicorn --max-requests 10 会频繁重启 worker，
    # 纯内存字典会被清零 → 5 分钟限流形同虚设。
    from app.blueprints import backtest as BT
    check("不再有进程内存限流字典",
          not hasattr(BT, "_task_last_run"), "发现 _task_last_run 残留")
    check("db 提供落库限流查询", hasattr(D, "seconds_since_last_task"),
          "缺 seconds_since_last_task")
    ages = D.seconds_since_last_task(["__no_such_task__"], 300)
    check("不存在的任务返回空 ages", ages == {}, str(ages))
    _tid = D.log_task_start("manual___probe__", {})
    D.log_task_finish(_tid, "succeeded", "probe")
    ages2 = D.seconds_since_last_task(["manual___probe__"], 300)
    check("刚落库的任务 age 在窗口内",
          0 <= ages2.get("manual___probe__", -1) < 300, str(ages2))
    check("窗口外查询返回空",
          D.seconds_since_last_task(["manual___probe__"], 0) == {},
          str(D.seconds_since_last_task(["manual___probe__"], 0)))
    with D.get_conn() as _c:
        D._exec(_c, "DELETE FROM task_logs WHERE task_name=%s", ("manual___probe__",))

    r = cli.post("/api/tasks/rm_-rf/run", headers=H, json={})
    check("非白名单任务 400", r.status_code == 400, str(r.status_code))

    r = cli.post("/api/tasks/requeue_backtests/run", headers=H, json={})
    check("白名单任务触发 200", r.status_code == 200, str(r.status_code))
    r2 = cli.post("/api/tasks/requeue_backtests/run", headers=H, json={})
    check("同一任务 5 分钟内限流 429", r2.status_code == 429, str(r2.status_code))
    b2 = r2.get_json() or {}
    check("429 带 throttled 与剩余秒数文案",
          b2.get("throttled") is True and "后再试" in (b2.get("message") or ""), str(b2))
    # 限流是「按任务」而非全局：另一个任务此刻仍应可触发
    tb2 = (cli.get("/api/tasks").get_json() or {})
    check("cooldown_left 记下刚触发的任务",
          (tb2.get("cooldown_left") or {}).get("requeue_backtests", 0) > 0,
          str(tb2.get("cooldown_left")))
    check("未触发过的任务不在 cooldown_left",
          "sync_calendar" not in (tb2.get("cooldown_left") or {}),
          str(tb2.get("cooldown_left")))
    # 筛选参数真实生效
    tb3 = (cli.get("/api/tasks?task_name=__no_such_task__").get_json() or {})
    check("task_name 筛选无匹配返回空 logs", tb3.get("logs") == [], str(tb3.get("logs"))[:120])
    tb4 = (cli.get("/api/tasks?limit=1").get_json() or {})
    check("limit 参数生效", len(tb4.get("logs") or []) <= 1, str(len(tb4.get("logs") or [])))

    clean(D)

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
