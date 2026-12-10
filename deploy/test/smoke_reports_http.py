#!/usr/bin/env python3
"""§7 报告池（#/reports）真实 HTTP 联调（生产 web 进程 + 生产库）

与 verify_reports.py（test client + 测试库 + 造数）互补：这里打真实端口，
把 /api/runs 与 /api/report/<id> 下发的命中率，与生产库 GROUP BY 的结果
**逐值对账**，确认列表里的数字不是前端编的、也没有把「未对账」假报成 0%。

安全约束：
- **不动 admin 账号**：库是口令唯一权威，自建临时账号 __smoke_rpt__ 登录，finally 删除。
- **只读业务数据**：全程不写 runs / predictions，不触发流水线，不改配置。
- 不删任何生产数据（临时账号除外）。

用法：
    docker compose exec -T web python deploy/test/smoke_reports_http.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, "/app")

import requests  # noqa: E402

import db as D  # noqa: E402

BASE = os.environ.get("SF_SMOKE_BASE", "http://127.0.0.1:8501").rstrip("/")
S = requests.Session()
S.trust_env = False          # 本机代理会吞回环请求
PASS, FAIL = [], []

SMOKE_USER = "__smoke_rpt__"
SMOKE_PW = "SmokeRpt_2026_pwd"


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  OK " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def call(method, path, body=None, csrf=None):
    h = {"X-CSRF-Token": csrf} if csrf else {}
    r = S.request(method, BASE + path, json=body, headers=h, timeout=60)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, {}


def drop_smoke_user():
    try:
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users WHERE username=%s", (SMOKE_USER,))
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] 临时账号清理失败，请手工删除 {SMOKE_USER}：{e}")


def db_truth():
    """直接用 SQL 算一遍真值，不经任何 DAO —— 避免「用被测代码验被测代码」。"""
    with D.get_conn() as conn:
        rows = D._rows(D._exec(conn, """
            SELECT run_id, COUNT(*) AS n_pred,
                   SUM(hit IS NOT NULL) AS settled,
                   SUM(hit = 1) AS hits,
                   AVG(result_pct) AS avg_pct
              FROM predictions GROUP BY run_id"""))
        # 排序口径必须与 db.list_runs 完全一致（runs 表无 id 列）
        runs = D._rows(D._exec(conn,
                               "SELECT run_id FROM runs ORDER BY generated_at DESC LIMIT 200"))
    out = {}
    for r in rows:
        n = int(r["n_pred"] or 0)
        st = int(r["settled"] or 0)
        hi = int(r["hits"] or 0)
        avg = r["avg_pct"]
        out[r["run_id"]] = {
            "n_pred": n, "settled": st, "hits": hi, "pending": n - st,
            "rate": round(hi * 100.0 / st, 1) if st else None,
            "avg_pct": None if avg is None else round(float(avg), 2),
        }
    return out, [r["run_id"] for r in runs]


def main() -> int:
    drop_smoke_user()
    D.upsert_user(SMOKE_USER, D._hash_password(SMOKE_PW),
                  note="§7 联调临时账号（脚本结束自动删除）", must_change=0)
    try:
        return run()
    finally:
        drop_smoke_user()


def run() -> int:
    sc, d = call("POST", "/api/login", {"username": SMOKE_USER, "password": SMOKE_PW})
    csrf = d.get("csrf_token")
    check("生产登录（临时账号）", sc == 200 and bool(csrf), str(sc))
    if not csrf:
        return 1

    truth, run_ids = db_truth()
    print(f"\n  [库内] runs={len(run_ids)} 期，predictions 覆盖 {len(truth)} 期，"
          f"已对账期={sum(1 for v in truth.values() if v['settled'])}")

    # ---- A 列表接口契约 ----
    print("\n[A] /api/runs 契约")
    anon = requests.Session()
    anon.trust_env = False
    ra = anon.get(BASE + "/api/runs", timeout=30)
    check("未登录 401", ra.status_code == 401, str(ra.status_code))

    sc, d = call("GET", "/api/runs")
    check("GET 列表 200", sc == 200, str(sc))
    check("返回含 runs", isinstance(d.get("runs"), list))
    note = d.get("hit_note") or ""
    check("口径说明写明分母是已对账数", "已对账数" in note, note[:60])
    check("口径说明写明未对账不计 0%", "不计 0%" in note, note[:60])

    runs = d.get("runs") or []
    check("列表非空（生产已有报告）", len(runs) > 0, str(len(runs)))
    if not runs:
        return report()

    r0 = runs[0]
    for k in ("run_id", "generated_at", "market_trend", "market_score",
              "stock_count", "news_count", "is_trading_day",
              "hit_stats", "hit_rate", "hit_settled", "hit_total"):
        check(f"列表项含 {k}", k in r0)
    hs = r0.get("hit_stats") or {}
    for k in ("n_pred", "settled", "hits", "pending", "rate", "avg_pct"):
        check(f"hit_stats 含 {k}", k in hs)

    # ---- B 与库内 GROUP BY 逐值对账 ----
    print("\n[B] 列表命中率与库内逐值对账")
    empty = {"n_pred": 0, "settled": 0, "hits": 0, "pending": 0,
             "rate": None, "avg_pct": None}
    mismatch = []
    for r in runs:
        rid = r["run_id"]
        want = truth.get(rid, empty)
        got = r.get("hit_stats") or {}
        for k in ("n_pred", "settled", "hits", "pending", "rate", "avg_pct"):
            if got.get(k) != want[k]:
                mismatch.append(f"{rid}.{k}: 接口={got.get(k)} 库={want[k]}")
        # 平铺字段必须与 hit_stats 同源
        if r.get("hit_rate") != want["rate"]:
            mismatch.append(f"{rid}.hit_rate 平铺不一致")
        if r.get("hit_settled") != want["settled"]:
            mismatch.append(f"{rid}.hit_settled 平铺不一致")
        if r.get("hit_total") != want["n_pred"]:
            mismatch.append(f"{rid}.hit_total 平铺不一致")
    check(f"{len(runs)} 期 × 6 字段 + 3 平铺字段全部与库一致",
          not mismatch, "; ".join(mismatch[:5]))

    # ---- C 三态口径：未对账绝不假报 0 ----
    print("\n[C] 未对账 vs 真 0% 严格区分")
    unsettled = [r for r in runs if (r.get("hit_stats") or {}).get("n_pred", 0) > 0
                 and (r.get("hit_stats") or {}).get("settled", 0) == 0]
    zero_real = [r for r in runs if (r.get("hit_stats") or {}).get("settled", 0) > 0
                 and (r.get("hit_stats") or {}).get("hits", 0) == 0]
    print(f"  [分布] 有预测但未对账 {len(unsettled)} 期；对账了全错(真0%) {len(zero_real)} 期")
    bad_null = [r["run_id"] for r in unsettled if r.get("hit_rate") is not None]
    check("未对账期 hit_rate 一律 null（不是 0）", not bad_null, str(bad_null[:5]))
    bad_zero = [r["run_id"] for r in zero_real if r.get("hit_rate") != 0.0]
    if zero_real:
        check("对账全错期 hit_rate 是真 0.0", not bad_zero, str(bad_zero[:5]))
    else:
        # 不能让空集平凡通过冒充「已验证」。生产库当前无此形态时如实标注，
        # 该形态的实证由 verify_reports.py（造数：hit=0 与 NULL 严格区分）覆盖。
        print("  SKIP 生产库暂无「对账了全错」的期，真 0.0% 形态由 verify_reports.py 造数覆盖")
    partial = [r for r in runs if 0 < (r["hit_stats"]["settled"] or 0)
               < (r["hit_stats"]["n_pred"] or 0)]
    if partial:
        okp = all(abs(r["hit_rate"] - round(r["hit_stats"]["hits"] * 100.0
                                            / r["hit_stats"]["settled"], 1)) < 0.05
                  for r in partial)
        check("部分对账期分母取已对账数（非预测总数）", okp)
    else:
        print("  SKIP 生产库暂无「部分对账」的期，分母口径由 verify_reports.py 造数覆盖")
    nopred = [r for r in runs if (r.get("hit_stats") or {}).get("n_pred", 0) == 0]
    check("无预测期 rate 为 null 且 pending=0",
          all(r.get("hit_rate") is None and (r["hit_stats"]["pending"] == 0) for r in nopred),
          str([r["run_id"] for r in nopred][:5]))

    # 整体命中率必须按条加权（前端同口径），这里核验后端给的原料够算
    tot_settled = sum((r["hit_stats"]["settled"] or 0) for r in runs)
    tot_hits = sum((r["hit_stats"]["hits"] or 0) for r in runs)
    tot_pending = sum((r["hit_stats"]["pending"] or 0) for r in runs)
    weighted = round(tot_hits * 1000.0 / tot_settled) / 10 if tot_settled else None
    rates = [r["hit_rate"] for r in runs if r["hit_rate"] is not None]
    simple = round(sum(rates) / len(rates), 1) if rates else None
    print(f"  [口径] 按条加权={weighted}%  各期简单平均={simple}%  "
          f"已对账={tot_settled} 待对账={tot_pending}")
    check("按条加权可由接口原料复算", weighted is None or isinstance(weighted, float))

    # ---- D limit 边界 ----
    print("\n[D] limit 边界")
    sc, d1 = call("GET", "/api/runs?limit=1")
    check("limit=1 只回 1 期", sc == 200 and len(d1.get("runs") or []) == 1,
          str(len(d1.get("runs") or [])))
    sc, dcap = call("GET", "/api/runs?limit=99999")
    check("limit 上限 200 不报错", sc == 200 and len(dcap.get("runs") or []) <= 200, str(sc))
    sc, dneg = call("GET", "/api/runs?limit=-5")
    check("limit 负数落 1", sc == 200 and len(dneg.get("runs") or []) == 1,
          str(len(dneg.get("runs") or [])))
    sc, dbad = call("GET", "/api/runs?limit=abc")
    check("limit 非法回落默认", sc == 200 and len(dbad.get("runs") or []) > 0, str(sc))
    sc, d3 = call("GET", "/api/runs?limit=3")
    ids3 = [r["run_id"] for r in (d3.get("runs") or [])]
    check("limit 取最近 N 期（与库排序一致）", ids3 == run_ids[:3], f"{ids3} vs {run_ids[:3]}")

    # ---- E 详情与列表同源 ----
    print("\n[E] /api/report/<id> 命中率与列表同源")
    for r in runs[:3]:
        rid = r["run_id"]
        sc, dd = call("GET", "/api/report/" + rid)
        check(f"{rid} 详情 200", sc == 200, str(sc))
        if sc != 200:
            continue
        check(f"{rid} 详情含 hit_stats", "hit_stats" in dd)
        dh = dd.get("hit_stats") or {}
        lh = r.get("hit_stats") or {}
        check(f"{rid} 详情与列表命中率一致", dh == lh, f"{dh} vs {lh}")
        want = truth.get(rid, empty)
        check(f"{rid} 详情与库一致", all(dh.get(k) == want[k] for k in want),
              f"{dh} vs {want}")

    # 两种错误要分开：格式非法 → 400；格式合法但库里没有 → 404
    sc, dnf = call("GET", "/api/report/99999999_000000")
    check("格式合法但不存在的期 404", sc == 404, str(sc))
    check("404 错误码语义正确", dnf.get("error") == "not_found", str(dnf))
    sc, dbr = call("GET", "/api/report/__not_exist_run__")
    check("格式非法的期 400", sc == 400, str(sc))
    check("400 错误码语义正确", dbr.get("error") == "bad_request", str(dbr))
    sc, _ = call("GET", "/api/report/99999999_000000/html")
    check("不存在的期原始报告 404", sc == 404, str(sc))

    # ---- F 静态资源与路由（迁移后旧书签不失效由前端兜底，这里验资源可达）----
    print("\n[F] 前端资源")
    rb = S.get(BASE + "/static/js/bundle.js", timeout=60)
    check("bundle.js 200", rb.status_code == 200, str(rb.status_code))
    check("bundle 是 JS 不是 SPA 兜底 HTML",
          "javascript" in rb.headers.get("Content-Type", "")
          or not rb.text.lstrip().startswith("<"),
          rb.headers.get("Content-Type", ""))
    import re
    txt = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), rb.text)
    txt = txt.replace("\\xB7", "\u00b7").replace("\\x", "\\x")
    for kw in ("报告中心", "未对账", "命中率", "分母是已对账数", "仅看已对账", "报告明细"):
        check(f"线上 bundle 含「{kw}」", kw in txt)
    check("线上 bundle 已含 #/reports 路由", "#/reports" in txt)

    return report()


def report() -> int:
    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  FAIL " + f)
    print("=" * 68)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())