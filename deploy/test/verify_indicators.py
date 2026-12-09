#!/usr/bin/env python3
"""M3 指标版本管理验收脚本（PRD §8.1，回测可复现的硬依赖）

覆盖：
A. 版本 DAO：播种幂等 / 创建递增 / active 唯一 / activate=False 不抢生效位 /
   回滚=切 active 不复制内容 / 历史链完整 / 未知 kind 拒绝
B. 权威源迁移：config.load_rules 读库 active 版本（文件不再参与）；
   save_rules 生成新版本 + 镜像文件；非法参数抛 ValueError；reset_rules 保留历史链
C. 校验（API 422）：权重和 / 阈值单调性 / 类型区间 / bands 降序 / 未知 key / bool
D. 指标 API：两组 meta+defaults+params / 版本列表过滤 / 快照详情 / 保存 201 /
   回滚 / validate 只校验不落库 / 鉴权与 CSRF
E. 回测绑定与快照冻结（§8.1.3）：创建时绑定 rule 版本 + 冻结 technical/rule 完整参数 /
   显式版本不存在或跨组报错 / 缺省绑当前 active / 快照落库不可变
F. 可复现（M3 验收标准「重跑同参数结果一致」）：
   - 同一任务改参/回滚后重跑，metrics/equity/trades 逐点一致
   - 不同 rule 版本创建的两个任务，快照互不影响
   - rules_override 注入确实改变分析层取值，退出后还原（注入不是摆设）
G. 对比归因：bt_compare 的 diffs 能列出 indicator_version 差异

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_indicators.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_indicators.py")

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def resp_text(r):
    """响应文本（ensure_ascii=False 会把中文转义成 \\uXXXX，先还原再断言）。"""
    return json.dumps(r.get_json(silent=True) or {}, ensure_ascii=False)


def raises(fn, exc=ValueError):
    try:
        fn()
    except exc as e:
        return True, str(e)
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    return False, ""


# ---------------------------------------------------------------- 合成夹具
# 与 verify_backtest_async 同款：正弦走势保证 ma/rsi 有真实交易，数值确定不受行情影响。
FIX_CODE, FIX_MARKET = "600001", "SH"
N_BARS = 120
BASE_DATE = "2026-01-05"


def trading_dates(n, start=BASE_DATE):
    import datetime as dt
    d = dt.date.fromisoformat(start)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def seed_klines(D):
    import math as _m
    dates = trading_dates(N_BARS)
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM klines WHERE code=%s AND market=%s", (FIX_CODE, FIX_MARKET))
        rows = []
        for i, d in enumerate(dates):
            px = round(10.0 * (1 + 0.25 * _m.sin(2 * _m.pi * i / 30.0)), 4)
            rows.append((FIX_CODE, FIX_MARKET, d, px, px, px, px, 100000))
        cur.executemany("""INSERT INTO klines
            (code, market, date, open, high, low, close, volume)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
    return dates


def clean(D):
    """清掉本脚本造的数据。indicator_versions / bt_runs 是测试库专属表，整表清。"""
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM klines WHERE code=%s", (FIX_CODE,))
        for t in ("bt_metrics", "bt_equity", "bt_trades", "bt_per_stock"):
            cur.execute(f"DELETE FROM {t}")
        cur.execute("DELETE FROM bt_runs")
        cur.execute("DELETE FROM indicator_versions")


def snapshot_of(D, run_id):
    row = D.get_bt_run(run_id)
    return (row or {}).get("indicator_snapshot")


def result_fingerprint(D, run_id):
    """任务结果的完整指纹：metrics 全字段 + 逐日净值 + 逐笔交易。"""
    row = D.get_bt_run(run_id)
    metrics = {k: row.get(k) for k in D.BT_METRIC_COLS}
    eq = [(e["date"], float(e["equity"])) for e in D.get_bt_equity(run_id)]
    tr = D.get_bt_trades(run_id, page_size=500)["items"]
    trades = [(t["entry_date"], t["exit_date"], float(t["entry_price"] or 0),
               float(t["exit_price"] or 0), int(t["shares"] or 0)) for t in tr]
    return json.dumps({"m": metrics, "e": eq, "t": trades},
                      ensure_ascii=False, sort_keys=True, default=str)


def main() -> int:  # noqa: PLR0915
    import db as D
    import config as C
    import indicator_params as IP

    D.init_db()
    clean(D)
    D.ensure_indicator_seed()
    seed_klines(D)

    # ==========================================================
    print("\nA. 版本 DAO（播种 / 创建 / active 唯一 / 回滚）")
    # ==========================================================
    for kind in IP.KINDS:
        act = D.get_active_indicator(kind)
        check(f"播种后 {kind} 有 active 版本", act is not None and act["version"] == "v1",
              str(act and act["version"]))
    again = D.ensure_indicator_seed()
    check("播种幂等（已有版本不重复建）", again == {}, str(again))
    check("rule 种子含全部 43 项",
          len(D.get_active_indicator("rule")["params"]) == len(C.DEFAULT_RULES),
          str(len(D.get_active_indicator("rule")["params"])))

    p2, errs = IP.validate_params("rule", {**C.DEFAULT_RULES, "dir_bull": 70.0})
    check("构造合法 rule 参数", not errs, str(errs))
    v2 = D.create_indicator_version("rule", p2, note="验收 v2", created_by="tester")
    check("创建返回 v2", v2["version"] == "v2", str(v2["version"]))
    check("新版本立即生效", D.get_active_indicator("rule")["id"] == v2["id"])
    check("created_by 落库", v2["created_by"] == "tester", str(v2["created_by"]))
    with D.get_conn() as conn:
        n_act = D._rows(D._exec(conn,
            "SELECT COUNT(*) n FROM indicator_versions WHERE kind='rule' AND is_active=1"))[0]["n"]
    check("同 kind active 唯一", int(n_act) == 1, str(n_act))

    v3 = D.create_indicator_version("rule", p2, note="验收 v3 不激活", activate=False)
    check("activate=False 不抢生效位",
          v3["is_active"] is False and D.get_active_indicator("rule")["id"] == v2["id"])

    # 回滚到 v1：内容不变，只是 active 切换
    v1 = D.list_indicator_versions("rule", limit=100)[-1]
    back = D.activate_indicator_version(v1["id"])
    check("回滚切 active 到 v1", back["id"] == v1["id"] and back["is_active"] is True)
    check("回滚不复制内容（版本号仍是 v1）", back["version"] == "v1")
    check("回滚后 load_rules 读到 v1 参数",
          abs(C.load_rules()["dir_bull"] - v1["params"]["dir_bull"]) < 1e-9)
    check("历史链完整（3 个版本都在）", len(D.list_indicator_versions("rule")) == 3,
          str(len(D.list_indicator_versions("rule"))))
    ok, msg = raises(lambda: D.activate_indicator_version(999999))
    check("激活不存在版本抛 ValueError", ok and "不存在" in msg, msg)
    ok, msg = raises(lambda: D.list_indicator_versions("bogus"))
    check("未知 kind 拒绝", ok, msg)
    check("get_indicator_version 不存在返回 None", D.get_indicator_version(999999) is None)

    # ==========================================================
    print("\nB. 权威源迁移（load_rules / save_rules / reset_rules）")
    # ==========================================================
    D.activate_indicator_version(v2["id"])
    check("load_rules 读库 active（dir_bull=70）",
          abs(C.load_rules()["dir_bull"] - 70.0) < 1e-9, str(C.load_rules()["dir_bull"]))
    # 文件里写一个不同的值：库 active 存在时文件不得参与
    C.DATA_DIR.mkdir(parents=True, exist_ok=True)
    backup_file = C.RULES_PATH.read_bytes() if C.RULES_PATH.exists() else None
    C.RULES_PATH.write_text(json.dumps({"dir_bull": 55.0}), encoding="utf-8")
    check("库 active 存在时文件不参与（仍是 70 不是 55）",
          abs(C.load_rules()["dir_bull"] - 70.0) < 1e-9, str(C.load_rules()["dir_bull"]))

    C.save_rules({**C.load_rules(), "dir_bull": 66.0})
    check("save_rules 生成新版本并生效",
          abs(C.load_rules()["dir_bull"] - 66.0) < 1e-9, str(C.load_rules()["dir_bull"]))
    check("save_rules 镜像到文件（兜底快照）",
          abs(json.loads(C.RULES_PATH.read_text(encoding="utf-8"))["dir_bull"] - 66.0) < 1e-9)
    ok, msg = raises(lambda: C.save_rules({**C.DEFAULT_RULES, "w_fund": 0.9}))
    check("save_rules 非法参数抛 ValueError（权重和）", ok and "权重" in msg, msg)

    n_before = len(D.list_indicator_versions("rule"))
    C.reset_rules()
    check("reset_rules 后回到默认值",
          abs(C.load_rules()["dir_bull"] - C.DEFAULT_RULES["dir_bull"]) < 1e-9)
    check("reset_rules 保留历史链（新增版本而非清空）",
          len(D.list_indicator_versions("rule")) == n_before + 1)
    if backup_file is not None:
        C.RULES_PATH.write_bytes(backup_file)
    elif C.RULES_PATH.exists():
        C.RULES_PATH.unlink()

    # ==========================================================
    print("\nC+D. 指标 API（校验 422 / 保存 / 回滚 / validate）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    check("匿名 GET /api/indicators 401", cli.get("/api/indicators").status_code == 401)
    r = cli.post("/api/login", json={"username": os.environ.get("SF_ADMIN_USER", "admin"),
                                     "password": os.environ["SF_ADMIN_PASSWORD"]})
    csrf = (r.get_json() or {}).get("csrf_token", "")
    check("登录成功", r.status_code == 200 and bool(csrf))
    H = {"X-CSRF-Token": csrf}

    r = cli.get("/api/indicators")
    body = r.get_json() or {}
    check("GET /api/indicators 200 两组齐全",
          r.status_code == 200 and set(body.get("kinds") or {}) == {"technical", "rule"},
          str(r.status_code))
    tech = (body.get("kinds") or {}).get("technical") or {}
    rule = (body.get("kinds") or {}).get("rule") or {}
    check("technical meta 11 项 / rule meta 43 项",
          len(tech.get("meta") or []) == 11 and len(rule.get("meta") or []) == 43,
          f'{len(tech.get("meta") or [])}/{len(rule.get("meta") or [])}')
    check("meta 带 label/group/impact（前端表单与影响提示的数据源）",
          all(all(k in m for k in ("label", "group", "impact")) for m in tech.get("meta") or []))
    check("返回当前生效版本与参数", bool(tech.get("active")) and bool(rule.get("params")))

    r = cli.get("/api/indicators/versions?kind=rule")
    vb = r.get_json() or {}
    check("版本列表按 kind 过滤", r.status_code == 200 and
          all(x["kind"] == "rule" for x in vb.get("items") or []))
    check("版本列表不带完整 params（轻量视图）",
          all("params" not in x for x in vb.get("items") or []))
    check("非法 kind 400", cli.get("/api/indicators/versions?kind=bogus").status_code == 400)

    bad_cases = [
        ({**C.DEFAULT_RULES, "w_fund": 0.5, "w_val": 0.5, "w_tech": 0.5}, "权重"),
        ({**C.DEFAULT_RULES, "dir_bull": 40.0}, "看涨阈值"),   # ≤ dir_bear=45，单调性
        ({**C.DEFAULT_RULES, "dir_bull": "abc"}, "数字"),
        ({**C.DEFAULT_RULES, "no_such_key": 1}, "未知参数"),
        ({**C.DEFAULT_RULES, "dir_bull": True}, "数字"),        # bool 拒绝
    ]
    for params, want in bad_cases:
        r = cli.post("/api/indicators", headers=H, json={"kind": "rule", "params": params})
        txt = resp_text(r)
        check(f"保存校验拒绝（{want}）422", r.status_code == 422 and want in txt,
              f"{r.status_code} {txt[:120]}")
    r = cli.post("/api/indicators", headers=H,
                 json={"kind": "technical", "params": {**IP.DEFAULT_TECH, "macd_fast": 30}})
    check("technical macd_fast>=slow 拒绝 422", r.status_code == 422, str(r.status_code))
    r = cli.post("/api/indicators", headers=H,
                 json={"kind": "technical", "params": {**IP.DEFAULT_TECH, "ma_periods": [20, 5]}})
    check("ma_periods 乱序拒绝 422", r.status_code == 422, str(r.status_code))
    r = cli.post("/api/indicators", headers=H, json={"kind": "bogus", "params": {}})
    check("未知 kind 400", r.status_code == 400, str(r.status_code))
    r = cli.post("/api/indicators", json={"kind": "rule", "params": C.DEFAULT_RULES})
    check("POST 无 CSRF 403", r.status_code == 403, str(r.status_code))

    # validate 只校验不落库
    n_before = len(D.list_indicator_versions("rule"))
    r = cli.post("/api/indicators/validate", headers=H,
                 json={"kind": "rule", "params": {**C.DEFAULT_RULES, "dir_bull": 75.0}})
    check("validate 合法返回 ok+规整参数",
          r.status_code == 200 and (r.get_json() or {}).get("ok") is True)
    check("validate 不产生新版本", len(D.list_indicator_versions("rule")) == n_before)
    r = cli.post("/api/indicators/validate", headers=H,
                 json={"kind": "rule", "params": {**C.DEFAULT_RULES, "w_fund": 0.9}})
    check("validate 非法 422 带 errors 数组",
          r.status_code == 422 and bool((r.get_json() or {}).get("errors")))

    # 保存新版本（部分参数语义：只传改动项）
    r = cli.post("/api/indicators", headers=H,
                 json={"kind": "rule", "params": {"dir_bull": 75.0}, "note": "验收保存"})
    sb = r.get_json() or {}
    check("部分参数保存 201", r.status_code == 201 and sb.get("ok") is True,
          f"{r.status_code} {sb}")
    saved_id = (sb.get("version") or {}).get("id")
    check("保存后生效版本即新版本",
          D.get_active_indicator("rule")["id"] == saved_id)
    check("缺失 key 补默认（43 项齐全）",
          len(D.get_indicator_version(saved_id)["params"]) == len(C.DEFAULT_RULES))
    check("保存记录修改人", (sb.get("version") or {}).get("created_by") == "admin",
          str((sb.get("version") or {}).get("created_by")))

    r = cli.get(f"/api/indicators/versions/{saved_id}")
    db_row = r.get_json() or {}
    check("快照详情 200 含完整 params",
          r.status_code == 200 and abs(db_row["params"]["dir_bull"] - 75.0) < 1e-9)
    check("快照详情不存在 404",
          cli.get("/api/indicators/versions/999999").status_code == 404)

    # 回滚到上一个版本
    prev = [x for x in D.list_indicator_versions("rule") if x["id"] != saved_id][0]
    r = cli.post(f"/api/indicators/versions/{prev['id']}/activate", headers=H)
    check("回滚 API 200", r.status_code == 200 and (r.get_json() or {}).get("ok") is True,
          str(r.status_code))
    check("回滚后 active 切换", D.get_active_indicator("rule")["id"] == prev["id"])
    check("回滚不存在版本 404",
          cli.post("/api/indicators/versions/999999/activate", headers=H).status_code == 404)

    # ==========================================================
    print("\nE. 回测绑定与快照冻结（§8.1.3）")
    # ==========================================================
    # 准备两个不同的 rule 版本：A=dir_bull 62（默认附近），B=dir_bull 80
    pa, _ = IP.validate_params("rule", {**C.DEFAULT_RULES, "dir_bull": 62.0})
    pb, _ = IP.validate_params("rule", {**C.DEFAULT_RULES, "dir_bull": 80.0})
    va = D.create_indicator_version("rule", pa, note="验收绑定 A")
    vb2 = D.create_indicator_version("rule", pb, note="验收绑定 B")   # 当前 active=B
    tech_v = D.create_indicator_version(
        "technical", IP.defaults("technical"), note="验收 technical")

    base_body = {"type": "single", "strategy": "ma", "code": FIX_CODE, "market": FIX_MARKET,
                 "params": {"fast": 3, "slow": 8}, "name": "IV-绑定"}
    r = cli.post("/api/backtest/runs", headers=H,
                 json={**base_body, "indicator_version_id": va["id"]})
    cb = r.get_json() or {}
    check("显式绑定版本创建 201", r.status_code == 201, f"{r.status_code} {cb}")
    rid_a = cb.get("id")
    check("响应回传绑定 id 与两组版本号",
          cb.get("indicator_version_id") == va["id"]
          and (cb.get("indicator_versions") or {}).get("rule", {}).get("version") == va["version"]
          and (cb.get("indicator_versions") or {}).get("technical", {}).get("version") == tech_v["version"],
          str(cb.get("indicator_versions")))
    snap_a = snapshot_of(D, rid_a)
    check("快照冻结 rule 参数（dir_bull=62）",
          snap_a and abs(snap_a["rule"]["dir_bull"] - 62.0) < 1e-9, str(snap_a and snap_a["rule"]["dir_bull"]))
    check("快照冻结 technical 参数（11 项齐全）",
          snap_a and len(snap_a["technical"]) == len(IP.DEFAULT_TECH))
    check("快照记录两组版本 id+version",
          snap_a["versions"]["rule"]["id"] == va["id"]
          and snap_a["versions"]["technical"]["id"] == tech_v["id"])
    check("bt_runs.indicator_version_id 落库",
          D.get_bt_run(rid_a)["indicator_version_id"] == va["id"])

    # 缺省绑定：不传 id → 绑当前 active（B）
    r = cli.post("/api/backtest/runs", headers=H, json={**base_body, "name": "IV-缺省"})
    rid_b = (r.get_json() or {}).get("id")
    check("缺省绑当前 active rule 版本",
          D.get_bt_run(rid_b)["indicator_version_id"] == vb2["id"])
    check("缺省任务快照 dir_bull=80",
          abs(snapshot_of(D, rid_b)["rule"]["dir_bull"] - 80.0) < 1e-9)

    # 非法绑定
    r = cli.post("/api/backtest/runs", headers=H,
                 json={**base_body, "indicator_version_id": 999999})
    check("绑定不存在版本 400", r.status_code == 400 and "不存在" in resp_text(r),
          str(r.status_code))
    r = cli.post("/api/backtest/runs", headers=H,
                 json={**base_body, "indicator_version_id": tech_v["id"]})
    check("绑定 technical 组版本 400（回测需 rule 组）",
          r.status_code == 400 and "rule" in resp_text(r), str(r.status_code))
    r = cli.post("/api/backtest/runs", headers=H,
                 json={**base_body, "indicator_version_id": "abc"})
    check("绑定非整数 400", r.status_code == 400, str(r.status_code))

    # ==========================================================
    print("\nF. 可复现（M3 验收：重跑同参数结果一致）")
    # ==========================================================
    import worker as W

    check("任务 A 首跑成功", W.run_one(D.get_bt_run(rid_a)) is True,
          str((D.get_bt_run(rid_a) or {}).get("error")))
    fp_a1 = result_fingerprint(D, rid_a)
    check("任务 A 有真实交易（夹具走势有效）",
          int((D.get_bt_run(rid_a).get("n_trades") or 0)) > 0)

    # 改参：把 active 切到 B，再新建一个 technical 版本——都不许影响任务 A 的重跑
    D.activate_indicator_version(vb2["id"])
    D.create_indicator_version("technical",
                               {**IP.DEFAULT_TECH, "rsi_period": 7}, note="改参干扰")
    check("任务 A 重跑成功", W.run_one(D.get_bt_run(rid_a)) is True)
    fp_a2 = result_fingerprint(D, rid_a)
    check("改参后重跑结果逐点一致（metrics+equity+trades）", fp_a1 == fp_a2,
          "指纹不一致" if fp_a1 != fp_a2 else "")
    check("重跑不改快照（仍冻结 dir_bull=62）",
          abs(snapshot_of(D, rid_a)["rule"]["dir_bull"] - 62.0) < 1e-9)

    # 回滚 active 到 A 版本，任务 B（冻结 80）重跑也不许变
    check("任务 B 首跑成功", W.run_one(D.get_bt_run(rid_b)) is True)
    fp_b1 = result_fingerprint(D, rid_b)
    D.activate_indicator_version(va["id"])
    check("任务 B 重跑成功", W.run_one(D.get_bt_run(rid_b)) is True)
    check("回滚后任务 B 重跑结果不变", fp_b1 == result_fingerprint(D, rid_b))

    # 注入不是摆设：rules_override 确实改变分析层取值，退出后还原
    import analysis as A
    outside = A._R()["dir_bull"]
    with A.rules_override({"dir_bull": 99.0}):
        inside = A._R()["dir_bull"]
    after = A._R()["dir_bull"]
    check("rules_override 注入生效（99）", abs(inside - 99.0) < 1e-9, str(inside))
    check("退出上下文后还原", abs(after - outside) < 1e-9, f"{outside} -> {after}")

    # 任务详情/列表带真实版本号（前端展示的数据源）
    detail = D.get_bt_run(rid_a)
    check("详情带 indicator_version 版本号", detail.get("indicator_version") == va["version"],
          str(detail.get("indicator_version")))
    lst = D.list_bt_runs()
    check("列表带 indicator_version",
          all("indicator_version" in x for x in lst["items"]))

    # ==========================================================
    print("\nG. 对比归因（indicator_version 进 diffs）")
    # ==========================================================
    cmp = D.bt_compare([rid_a, rid_b])
    check("compare 返回 runs/equity/diffs", all(k in cmp for k in ("runs", "equity", "diffs")))
    check("同策略同参数、仅指标版本不同 → diffs 只列 indicator_version",
          set(cmp.get("diffs") or {}) == {"indicator_version"},
          str(list(cmp.get("diffs") or {})))
    check("compare runs 带版本号",
          {r["indicator_version"] for r in cmp["runs"]} == {va["version"], vb2["version"]})

    # API 层 compare 同样透传
    r = cli.post("/api/backtest/compare", headers=H, json={"run_ids": [rid_a, rid_b]})
    cb2 = r.get_json() or {}
    check("API compare 200 且 diffs 含 indicator_version",
          r.status_code == 200 and "indicator_version" in (cb2.get("diffs") or {}),
          str(r.status_code))

    # ==========================================================
    print("\nH. 设置页规则链路（save/reset 经版本管理，不再无校验覆盖文件）")
    # ==========================================================
    r = cli.post("/api/settings", headers=H,
                 json={"action": "save", "rules": {"dir_bull": 77.0}})
    check("设置页保存规则 200", r.status_code == 200, str(r.status_code))
    check("设置页保存生成新版本并生效",
          abs(D.get_active_indicator("rule")["params"]["dir_bull"] - 77.0) < 1e-9)
    r = cli.post("/api/settings", headers=H,
                 json={"action": "save", "rules": {"w_fund": 0.9}})
    check("设置页非法规则 422（原因透传）",
          r.status_code == 422 and "权重" in resp_text(r), str(r.status_code))
    r = cli.post("/api/settings", headers=H, json={"action": "reset_rules"})
    check("设置页恢复默认 200", r.status_code == 200, str(r.status_code))
    check("恢复默认后回到 DEFAULT_RULES",
          abs(D.get_active_indicator("rule")["params"]["dir_bull"]
              - C.DEFAULT_RULES["dir_bull"]) < 1e-9)
    # rules-only 保存不许清空 LLM 配置
    llm_before = C.load_llm_config()
    cli.post("/api/settings", headers=H, json={"action": "save", "rules": {"dir_bull": 68.0}})
    check("rules-only 保存不动 LLM 配置", C.load_llm_config() == llm_before)

    clean(D)
    # 清完再播种一次，让测试库回到「有默认版本」的可用状态
    D.ensure_indicator_seed()

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())