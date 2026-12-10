#!/usr/bin/env python3
"""§7 报告池验收：按期命中率聚合 + 列表/详情接口契约

覆盖：
A. run_hit_stats 三态口径（这是本轮核心，不能假报 0%）：
   - 全部未对账 → rate=None（不是 0.0）
   - 部分对账 → 分母是已对账数，不是预测总数
   - 全部对账 → 正常百分比；全错才是真 0.0
   - 无预测（非交易日跳过期）→ n_pred=0 且 rate=None
   - avg_pct 只算已对账标的，未对账的 NULL 不参与
B. list_runs_with_hits：一次聚合无 N+1；平铺字段与 hit_stats 一致；
   库里没有的期给空结构而不是报错
C. GET /api/runs：limit 参数与上限、hit_note 口径说明、鉴权
D. GET /api/report/<id>：hit_stats 与列表同源同值
E. 边界：hit=0 与 hit=NULL 必须区分（0 是「对账了但没命中」，NULL 是「没对账」）

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_reports.py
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

require_test_db("verify_reports.py")

os.environ["SF_NEWS_SCHEDULER"] = "0"
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


import db as D  # noqa: E402


def clean():
    with D.get_conn() as conn:
        for t in ("reports", "predictions", "pool_items", "runs", "users"):
            D._exec(conn, f"DELETE FROM {t}")


def mk_run(run_id, trading=1, stocks=0, trend="震荡"):
    D.save_run({
        "meta": {"run_id": run_id, "generated_at": "2026-12-%s 09:00:00" % run_id[6:8],
                 "run_weekday": "周一", "news_window": "w",
                 "is_trading_day": trading, "run_type": "scheduled"},
        "market_forecast": {"trend": trend, "composite_score": 55} if trading else {},
        "pool": {}, "stocks": [], "news": {"count": 3},
    })


def mk_pred(run_id, code, hit=None, pct=None):
    with D.get_conn() as conn:
        D._exec(conn, """INSERT INTO predictions
            (run_id, code, market, name, direction, confidence, composite_score,
             created_at, hit, result_pct)
            VALUES (%s,%s,'SH',%s,'看涨','中',60,'2026-12-10 09:00:00',%s,%s)""",
                (run_id, code, "标的" + code, hit, pct))


def main():
    D.init_db()
    clean()
    try:
        # ==================================== A. 三态口径
        print("\n[A] run_hit_stats 三态口径")
        mk_run("20261201_090000", stocks=4)      # 全未对账
        for c in ("600001", "600002", "600003", "600004"):
            mk_pred("20261201_090000", c)
        mk_run("20261202_090000", stocks=4)      # 部分对账：2 结算 1 中
        mk_pred("20261202_090000", "600011", 1, 3.0)
        mk_pred("20261202_090000", "600012", 0, -2.0)
        mk_pred("20261202_090000", "600013")
        mk_pred("20261202_090000", "600014")
        mk_run("20261203_090000", stocks=2)      # 全对账全中
        mk_pred("20261203_090000", "600021", 1, 5.0)
        mk_pred("20261203_090000", "600022", 1, 1.0)
        mk_run("20261204_090000", stocks=2)      # 全对账全错 → 真 0%
        mk_pred("20261204_090000", "600031", 0, -4.0)
        mk_pred("20261204_090000", "600032", 0, -1.0)
        mk_run("20261205_090000", trading=0)     # 非交易日，无预测

        st = D.run_hit_stats()
        a = st["20261201_090000"]
        check("全未对账 n_pred=4", a["n_pred"] == 4, str(a))
        check("全未对账 settled=0", a["settled"] == 0)
        check("全未对账 rate=None（不假报 0%）", a["rate"] is None, str(a["rate"]))
        check("全未对账 pending=4", a["pending"] == 4)
        check("全未对账 avg_pct=None", a["avg_pct"] is None)

        b = st["20261202_090000"]
        check("部分对账 settled=2", b["settled"] == 2, str(b))
        check("部分对账 rate=50%（分母是已对账数 2 而非总数 4）",
              b["rate"] == 50.0, str(b["rate"]))
        check("部分对账 pending=2", b["pending"] == 2)
        check("avg_pct 只算已对账（(3-2)/2=0.5）", b["avg_pct"] == 0.5, str(b["avg_pct"]))

        c = st["20261203_090000"]
        check("全对账全中 rate=100%", c["rate"] == 100.0, str(c))
        check("全对账 pending=0", c["pending"] == 0)
        check("avg_pct=(5+1)/2=3.0", c["avg_pct"] == 3.0, str(c["avg_pct"]))

        d = st["20261204_090000"]
        check("全对账全错 rate=0.0（真 0 与未对账 None 区分）",
              d["rate"] == 0.0 and d["rate"] is not None, str(d["rate"]))
        check("全错 hits=0 且 settled=2", d["hits"] == 0 and d["settled"] == 2)

        check("非交易日无预测 → 不在聚合结果里", "20261205_090000" not in st)

        # 指定期过滤
        one = D.run_hit_stats(["20261203_090000"])
        check("按 run_ids 过滤只返回指定期", list(one) == ["20261203_090000"], str(list(one)))
        check("不存在的期返回空 dict", D.run_hit_stats(["99999999_000000"]) == {})
        check("空列表入参等价全量", len(D.run_hit_stats([])) == len(st))

        # ==================================== B. 列表聚合
        print("\n[B] list_runs_with_hits")
        rows = D.list_runs_with_hits(50)
        check("返回全部 5 期", len(rows) == 5, str(len(rows)))
        by = {r["run_id"]: r for r in rows}
        check("平铺 hit_rate 与 hit_stats.rate 一致",
              all(r["hit_rate"] == r["hit_stats"]["rate"] for r in rows))
        check("平铺 hit_settled 一致",
              all(r["hit_settled"] == r["hit_stats"]["settled"] for r in rows))
        check("平铺 hit_total 一致",
              all(r["hit_total"] == r["hit_stats"]["n_pred"] for r in rows))
        e = by["20261205_090000"]
        check("无预测期给空结构而非缺字段", e["hit_stats"]["n_pred"] == 0, str(e["hit_stats"]))
        check("无预测期 hit_rate=None", e["hit_rate"] is None)
        check("非交易日期 is_trading_day=0", e["is_trading_day"] == 0)
        check("limit 生效", len(D.list_runs_with_hits(2)) == 2)
        check("按生成时间倒序", rows[0]["run_id"] == "20261205_090000", rows[0]["run_id"])

        # ==================================== C/D. API
        print("\n[C/D] 接口契约")
        from app import create_app
        app = create_app()
        app.config.update(TESTING=True)
        pw = "Reports_2026_pwd"
        D.ensure_admin_user("admin", pw)
        with D.get_conn() as conn:
            D._exec(conn, "UPDATE users SET password_hash=%s, must_change=0 WHERE username='admin'",
                    (D._hash_password(pw),))
        cli = app.test_client()
        r = cli.get("/api/runs")
        check("未登录 /api/runs 401", r.status_code == 401, str(r.status_code))
        r = cli.post("/api/login", json={"username": "admin", "password": pw})
        check("登录成功", r.status_code == 200, r.get_data(as_text=True)[:120])

        r = cli.get("/api/runs")
        check("GET /api/runs 200", r.status_code == 200)
        j = r.get_json() or {}
        check("返回含 runs", "runs" in j)
        check("返回含 hit_note 口径说明", "hit_note" in j)
        check("口径说明写明分母是已对账数",
              "已对账数" in (j.get("hit_note") or ""), str(j.get("hit_note")))
        check("口径说明写明未对账不计 0%",
              "不计 0%" in (j.get("hit_note") or ""), str(j.get("hit_note")))
        api_by = {x["run_id"]: x for x in j["runs"]}
        check("接口下发未对账期 hit_rate=None",
              api_by["20261201_090000"]["hit_rate"] is None)
        check("接口下发部分对账 50%",
              api_by["20261202_090000"]["hit_rate"] == 50.0,
              str(api_by["20261202_090000"]["hit_rate"]))
        check("接口下发全错期 0.0",
              api_by["20261204_090000"]["hit_rate"] == 0.0)
        check("每期带 hit_stats 明细",
              all("hit_stats" in x for x in j["runs"]))

        check("limit 参数生效", len((cli.get("/api/runs?limit=2").get_json())["runs"]) == 2)
        check("limit 非法回落 50",
              len((cli.get("/api/runs?limit=abc").get_json())["runs"]) == 5)
        check("limit 上限 200", cli.get("/api/runs?limit=99999").status_code == 200)
        check("limit 负数落 1",
              len((cli.get("/api/runs?limit=-5").get_json())["runs"]) == 1)

        r = cli.get("/api/report/20261202_090000")
        check("GET /api/report/<id> 200", r.status_code == 200, str(r.status_code))
        j = r.get_json() or {}
        check("详情返回 hit_stats", "hit_stats" in j)
        check("详情命中率与列表同源同值",
              j["hit_stats"]["rate"] == api_by["20261202_090000"]["hit_rate"],
              f"{j['hit_stats']} vs {api_by['20261202_090000']['hit_stats']}")
        check("详情 pending 一致",
              j["hit_stats"]["pending"] == api_by["20261202_090000"]["hit_stats"]["pending"])
        r = cli.get("/api/report/20261201_090000")
        check("详情未对账期 rate=None",
              (r.get_json() or {})["hit_stats"]["rate"] is None)
        r = cli.get("/api/report/20261205_090000")
        check("详情无预测期给空结构",
              (r.get_json() or {})["hit_stats"]["n_pred"] == 0)
        check("详情非法期号 400", cli.get("/api/report/abc").status_code == 400)
        check("详情不存在期号 404", cli.get("/api/report/99999999_000000").status_code == 404)

        # ==================================== E. hit=0 vs NULL
        print("\n[E] hit=0 与 hit=NULL 严格区分")
        clean()
        mk_run("20261210_090000", stocks=3)
        mk_pred("20261210_090000", "600101", 0, -1.0)   # 对账了没中
        mk_pred("20261210_090000", "600102")            # 没对账
        mk_pred("20261210_090000", "600103")            # 没对账
        s = D.run_hit_stats()["20261210_090000"]
        check("hit=0 计入 settled", s["settled"] == 1, str(s))
        check("hit=NULL 不计入 settled", s["pending"] == 2)
        check("单条对账未中 → rate=0.0 而非 None",
              s["rate"] == 0.0 and s["rate"] is not None, str(s["rate"]))
        check("n_pred 含未对账", s["n_pred"] == 3)

        # 空库
        clean()
        check("空库 run_hit_stats 返回 {}", D.run_hit_stats() == {})
        check("空库 list_runs_with_hits 返回 []", D.list_runs_with_hits(50) == [])

    finally:
        try:
            clean()
        except Exception:
            pass

    print(f"\n通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for n in FAIL:
            print("  - " + n)
        return 1
    print("报告池命中率与接口（PRD §7）验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())