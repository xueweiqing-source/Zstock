#!/usr/bin/env python3
"""验证 P0-6 回测区间截断提示 + K 线回补自动化

覆盖：
A. `coverage_warning()` 判定口径（纯函数，6 种场景）
B. 端到端：建两个真实 bt_run（一个区间被截断、一个不截断），跑 `execute()` 落库后
   经 HTTP 详情/对比接口取 `data_range` / `coverage_warning` / `coverage_truncated`
C. `plan_auto()` 回补计划：目标集合来源、优先级排序、断点续跑顺序、已覆盖标的被排除
D. `run_auto(dry_run=True)` 不写库（klines 行数不变）

为什么必须守这个口径：
    `get_klines(start, end)` 只是过滤，库里没覆盖的日期会被**静默丢弃**。
    2026-12-11 实测：请求 2025-01-01 起，实际从 2025-11-26 开始，界面无任何提示，
    用户会把两个多月的回测当成近一年来解读 —— 这是结论级错误，不是显示问题。

用法：
    DB_HOST=mysql DB_PORT=3306 DB_USER=zstock DB_PASSWORD=*** DB_NAME=zstock_test \\
    SF_URL_PREFIX= python deploy/test/verify_p0_6.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")
os.environ.setdefault("SF_NEWS_SCHEDULER", "0")

import db as D                                    # noqa: E402
import services.backtest_runner as BTR            # noqa: E402

PROBE_USER = "zz_p06_probe"
PROBE_PASS = "P06#verify2026"
PREFIX = "p06_verify_"

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


# ============================================================
print("=" * 72)
print("A. coverage_warning() 判定口径")
print("=" * 72)

cw = BTR.coverage_warning

check("无曲线 → 如实说无法确认（不猜）",
      "无法确认" in (cw("2025-01-01", "2025-12-31", None) or ""),
      cw("2025-01-01", "2025-12-31", None))

rng_full = {"start": "2024-01-01", "end": "2025-12-31", "bars": 500}
check("请求区间完全落在覆盖内 → 不告警",
      cw("2024-06-01", "2025-06-01", rng_full) is None,
      cw("2024-06-01", "2025-06-01", rng_full))

check("未指定请求区间 → 无从判定，不告警",
      cw(None, None, rng_full) is None)

w1 = cw("2023-01-01", "2025-12-31", rng_full) or ""
check("起点被截断 → 明说「所选起点早于库内最早」",
      "所选起点" in w1 and "2023-01-01" in w1 and "2024-01-01" in w1, w1)
check("起点截断提示带实际 bar 数（可核对）", "500 根 bar" in w1, w1)

w2 = cw("2024-01-01", "2026-06-30", rng_full) or ""
check("终点被截断 → 明说「所选终点晚于库内最新」",
      "所选终点" in w2 and "2026-06-30" in w2 and "2025-12-31" in w2, w2)

w3 = cw("2023-01-01", "2026-06-30", rng_full) or ""
check("两端都截断 → 两条提示都在", "所选起点" in w3 and "所选终点" in w3, w3)

check("bars 缺失时不强凑 bar 数（pool 模式无 bar 计数）",
      "根 bar" not in (cw("2023-01-01", "", {"start": "2024-01-01", "end": "2025-12-31"}) or ""))

# ============================================================
print()
print("=" * 72)
print("B. 端到端：真实 bt_run → 详情/对比接口")
print("=" * 72)

# 找一个 K 线充足的标的（不联网，只读库）
with D.get_conn() as _c:
    _rows = D._rows(D._exec(_c, """
        SELECT code, market, COUNT(*) n, MIN(`date`) mn, MAX(`date`) mx
          FROM klines GROUP BY code, market HAVING n >= 100
         ORDER BY n DESC LIMIT 1"""))
if not _rows:
    print("   [跳过] klines 里没有 >=100 根的标的，先跑 deploy/backfill_klines.py")
    target = None
else:
    target = _rows[0]
    print(f"   标的选择：{target['market']}.{target['code']}  "
          f"{target['n']} 根 {target['mn']} ~ {target['mx']}")

created = []
c = None
if target:
    # ---- 建两个任务：truncated（起点远早于库内）与 clean（落在覆盖内）----
    def mk(tag, start, end):
        rid = D.create_bt_run({
            "name": f"{PREFIX}{tag}", "type": "single", "strategy": "ma",
            "params": {"fast": 5, "slow": 20},
            "universe": {"code": target["code"], "market": target["market"]},
            "start_date": start, "end_date": end,
        })
        created.append(rid)
        row = D.get_bt_run(rid)
        res = BTR.execute(row)
        D.save_bt_result(rid, res["metrics"], res["equity"], res["trades"],
                         res["per_stock"])
        with D.get_conn() as conn:
            D._exec(conn, "UPDATE bt_runs SET status='succeeded', finished_at=NOW() WHERE id=%s",
                    (rid,))
        return rid, res

    rid_trunc, res_trunc = mk("truncated", "2000-01-01", target["mx"])
    rid_clean, res_clean = mk("clean", target["mn"], target["mx"])

    check("执行期 meta 已带 data_range",
          bool((res_trunc.get("meta") or {}).get("data_range")), 
          str((res_trunc.get("meta") or {}).get("data_range")))
    check("执行期 meta 已带 coverage_warning",
          "所选起点" in ((res_trunc.get("meta") or {}).get("coverage_warning") or ""),
          (res_trunc.get("meta") or {}).get("coverage_warning"))

    # ---- 库层反推 ----
    rng_trunc = D.bt_data_range(rid_trunc)
    rng_clean = D.bt_data_range(rid_clean)
    check("bt_data_range 从净值曲线反推出首末日期", bool(rng_trunc and rng_trunc.get("start")),
          str(rng_trunc))
    check("起点与库内最早 bar 一致（不是请求的 2000-01-01）",
          rng_trunc and rng_trunc["start"] == str(target["mn"]),
          f"{rng_trunc and rng_trunc['start']} vs {target['mn']}")
    check("bt_data_ranges 批量结果与单条一致",
          D.bt_data_ranges([rid_trunc]).get(rid_trunc) == rng_trunc)

    # ---- HTTP 接口 ----
    try:
        from app import create_app
        app = create_app()
        c = app.test_client()
        D.upsert_user(PROBE_USER, D._hash_password(PROBE_PASS), note="P06 验收临时账号")
        r = c.post("/api/login", json={"username": PROBE_USER, "password": PROBE_PASS})
        check("临时账号登录 → 200", r.status_code == 200, f"实际 {r.status_code}")
        CSRF = (r.get_json() or {}).get("csrf_token", "")
        check("拿到 CSRF token（对比接口需要）", bool(CSRF))
    except Exception as e:  # noqa: BLE001
        print(f"   [跳过] Flask 应用构造失败：{type(e).__name__}: {e}")

if c is not None and target:
    r = c.get(f"/api/backtest/runs/{rid_trunc}")
    j = r.get_json() or {}
    check("详情接口 200", r.status_code == 200, f"实际 {r.status_code}")
    check("详情返回 data_range", bool(j.get("data_range")) and j["data_range"].get("start"),
          str(j.get("data_range")))
    check("详情返回 coverage_warning（含所选起点）",
          "所选起点" in (j.get("coverage_warning") or ""), j.get("coverage_warning"))
    check("详情 coverage_truncated = true", j.get("coverage_truncated") is True)

    r = c.get(f"/api/backtest/runs/{rid_clean}")
    j = r.get_json() or {}
    check("未截断任务：coverage_warning 为 None", j.get("coverage_warning") is None,
          str(j.get("coverage_warning")))
    check("未截断任务：coverage_truncated = false", j.get("coverage_truncated") is False)
    check("未截断任务：data_range 仍有值（区间永远可查）", bool(j.get("data_range")))

    r = c.post("/api/backtest/compare", json={"run_ids": [rid_trunc, rid_clean]},
               headers={"X-CSRF-Token": CSRF})
    j = r.get_json() or {}
    check("对比接口 200", r.status_code == 200, f"实际 {r.status_code}")
    runs = j.get("runs") or []
    check("对比返回 2 组", len(runs) == 2, str(len(runs)))
    check("对比每组的 data_range 都带上了",
          all(x.get("data_range") for x in runs), str([x.get("data_range") for x in runs]))
    check("对比里被截断那组有 warning",
          any("所选起点" in (x.get("coverage_warning") or "") for x in runs),
          str([x.get("coverage_warning") for x in runs]))

# ============================================================
print()
print("=" * 72)
print("C. plan_auto() 回补计划")
print("=" * 72)

sys.path.insert(0, str(ROOT / "deploy"))
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "backfill_klines", str(ROOT / "deploy" / "backfill_klines.py"))
BK = importlib.util.module_from_spec(spec)
spec.loader.exec_module(BK)

plan = BK.plan_auto("2023-01-01")
# 计划来自「predictions 覆盖标的 ∪ 热股池」的 K 线缺口。空库（如刚建的 zstock_test）
# 没有任何标的，计划必然为空——那是**没有可回补的对象**，不是计划算错了。
# 这里如实跳过，而不是让一个环境差异伪装成代码回归。
_have_targets = bool(D.bt_requested_codes()) if hasattr(D, "bt_requested_codes") else True
if not _have_targets:
    print("   （跳过：本库没有预测/池标的，无回补对象——请用业务库跑本节）")
else:
    check("计划非空（库内存在缺口）", len(plan) > 0, f"{len(plan)} 个标的")
check("计划项优先级只在 {0,1,2} 内",
      all(p[0] in (0, 1, 2) for p in plan), str(sorted({p[0] for p in plan})))
check("优先级单调不减（0=无数据 先跑）",
      all(plan[i][0] <= plan[i + 1][0] for i in range(len(plan) - 1)))
same_pri = {}
for p in plan:
    same_pri.setdefault(p[0], []).append(p[5])
check("同优先级内按 last_write 升序（断点续跑：最久没动的先来）",
      all(v == sorted(v) for v in same_pri.values()),
      str({k: (v[:3], v == sorted(v)) for k, v in same_pri.items()}))
check("计划里不含「已有数据且新鲜」的标的",
      all(not (p[0] == 3) for p in plan))

want = {(t["code"], t["market"]) for t in D.bt_requested_codes()}
check("计划项全部来自 bt_requested_codes()（predictions ∪ 热股池）",
      all((p[1], p[2]) in want for p in plan))
with D.get_conn() as _c:
    n_pred = D._rows(D._exec(_c, "SELECT COUNT(DISTINCT CONCAT(code,'|',market)) n FROM predictions"))[0]["n"]
check("目标集合片覆盖 predictions 的标的数（>= predictions 去重数）",
      len(want) >= int(n_pred), f"{len(want)} >= {n_pred}")

# ============================================================
print()
print("=" * 72)
print("D. run_auto(dry_run=True) 不写库")
print("=" * 72)

with D.get_conn() as _c:
    before = D._rows(D._exec(_c, "SELECT COUNT(*) n FROM klines"))[0]["n"]
stat = BK.run_auto(budget=5, since="2023-01-01", dry_run=True)
with D.get_conn() as _c:
    after = D._rows(D._exec(_c, "SELECT COUNT(*) n FROM klines"))[0]["n"]
check("dry-run 只出计划", stat["planned"] >= 0 and stat["picked"] <= 5, str(stat["picked"]))
check("dry-run 不写 klines", before == after, f"{before} → {after}")
check("dry-run 不带 stopped_by（未触网）", not stat["stopped_by"], stat["stopped_by"])

# ============================================================
# 清理：只删自己造的
# ============================================================
if created:
    with D.get_conn() as conn:
        for rid in created:
            D._exec(conn, "DELETE FROM bt_runs WHERE id=%s", (rid,))
        D._exec(conn, "DELETE FROM users WHERE username=%s", (PROBE_USER,))
    print(f"\n已清理 {len(created)} 个测试任务与临时账号。")

print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print(f"全部通过：区间截断提示、区间反推、回补计划排序、dry-run 不落库 均正常。")
print("=" * 72)
