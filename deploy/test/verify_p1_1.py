#!/usr/bin/env python3
"""验证 P1-1 回测对比组保存（`bt_compare_groups`）

覆盖：
A. DAO 层：数量校验 / 名称唯一 / 改名冲突 / 删除 / 展开（失效成员单独列出）
B. HTTP 契约：未登录 401、缺 CSRF 403、非法数量 400、重名 409（带可读原因）、
   列表带 alive/missing/selectable、一键展开直接返回完整 compare 数据
C. 失效兜底：组里成员被清掉后，展开必须 409 + 明确指出失效 id，
   **不能**静默返回 1 条曲线让人误当"两组对比"

为什么强调"失效要明说"：
    对比组存的是 id 数组，而回测任务有保留策略（`prune_bt_runs`）会自动清旧任务。
    组还在、成员没了是常态。静默丢一个 id，用户会以为自己当初只选了 2 个，
    或者以为对比页少画了一条 —— 两种误读都会导向错误结论。

用法：
    DB_HOST=mysql DB_PORT=3306 DB_USER=zstock DB_PASSWORD=*** DB_NAME=zstock_test \\
    SF_URL_PREFIX= python deploy/test/verify_p1_1.py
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

import db as D  # noqa: E402

PROBE_USER = "zz_p11_probe"
PROBE_PASS = "P11#verify2026"
PREFIX = "p11_verify_"

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


def mk_run(tag: str) -> int:
    """造一个"终态但无绩效"的回测任务：本用例只验对比组的存取契约，不算回测。"""
    return D.create_bt_run({
        "name": f"{PREFIX}{tag}", "type": "single", "strategy": "ma",
        "params": {"fast": 5, "slow": 20},
        "universe": {"code": "600519", "market": "SH"},
    })


created_runs, created_groups = [], []
r1, r2, r3 = mk_run("a"), mk_run("b"), mk_run("c")
created_runs += [r1, r2, r3]

# ============================================================
print("=" * 72)
print("A. DAO 层")
print("=" * 72)

check("空库对比组列表可读（不报错）", isinstance(D.list_compare_groups(), list))

try:
    D.save_compare_group("p11 单个", [r1])
    check("1 个回测被拒绝", False)
except ValueError as e:
    check("1 个回测被拒绝（需 2~5）", "2~5" in str(e), str(e))

try:
    D.save_compare_group("p11 六个", [r1, r2, r3, r1, r2, r3])
    check("6 个回测被拒绝", False)
except ValueError as e:
    check("6 个回测被拒绝", "2~5" in str(e), str(e))

try:
    D.save_compare_group("   ", [r1, r2])
    check("空名称被拒绝", False)
except ValueError as e:
    check("空名称被拒绝", "名称" in str(e), str(e))

gid = D.save_compare_group("p11 正式组", [r1, r2, r3], note="三组对比")
created_groups.append(gid)
check("合法创建返回 id", isinstance(gid, int) and gid > 0, str(gid))

g = D.get_compare_group(gid)
check("顺序原样保存（不排序，配色不能错位）", g["run_ids"] == [r1, r2, r3], str(g["run_ids"]))
check("note 落库", g["note"] == "三组对比", str(g["note"]))
check("created_at 是字符串（不是 datetime 对象）", isinstance(g["created_at"], str), type(g["created_at"]).__name__)

try:
    D.save_compare_group("p11 正式组", [r1, r2])
    check("重名被拒绝", False)
except ValueError as e:
    check("重名被拒绝且原因可读", "已存在" in str(e), str(e))

try:
    D.update_compare_group(gid, name="p11 正式组二")
    check("改名生效", D.get_compare_group(gid)["name"] == "p11 正式组二")
    gid2 = D.save_compare_group("p11 重名目标", [r1, r2])
    created_groups.append(gid2)
    try:
        D.update_compare_group(gid, name="p11 重名目标")
        check("改名撞车被拒绝", False)
    except ValueError as e:
        check("改名撞车被拒绝", "已存在" in str(e), str(e))
finally:
    D.update_compare_group(gid, name="p11 正式组")

packed = D.compare_group_runs(gid)
check("展开：成员全部存活", packed["missing"] == [] and packed["runs"] == [r1, r2, r3],
      f"missing={packed['missing']} runs={packed['runs']}")

with D.get_conn() as conn:
    D._exec(conn, "DELETE FROM bt_runs WHERE id=%s", (r3,))
packed = D.compare_group_runs(gid)
check("展开：失效成员单独列出（不静默丢）", packed["missing"] == [r3], str(packed["missing"]))
check("展开：存活成员仍返回", packed["runs"] == [r1, r2], str(packed["runs"]))
created_runs.remove(r3)

# ============================================================
print()
print("=" * 72)
print("B. HTTP 契约")
print("=" * 72)

from app import create_app  # noqa: E402

app = create_app()
cli = app.test_client()
anon = app.test_client()

check("未登录 GET → 401", anon.get("/api/backtest/compare-groups").status_code == 401)
check("未登录 POST → 401",
      anon.post("/api/backtest/compare-groups", json={}).status_code == 401)

D.upsert_user(PROBE_USER, D._hash_password(PROBE_PASS), note="P11 验收临时账号")
r = cli.post("/api/login", json={"username": PROBE_USER, "password": PROBE_PASS})
csrf = (r.get_json() or {}).get("csrf_token", "")
check("临时账号登录 → 200 且有 CSRF", r.status_code == 200 and bool(csrf), str(r.status_code))
H = {"X-CSRF-Token": csrf}

check("缺 CSRF 的 POST → 403",
      cli.post("/api/backtest/compare-groups", json={"name": "x", "run_ids": [r1, r2]}).status_code == 403)

r = cli.post("/api/backtest/compare-groups", headers=H,
             json={"name": "p11 api 组", "run_ids": [r1]})
check("非法数量 → 400 且说明原因",
      r.status_code == 400 and "2~5" in ((r.get_json() or {}).get("message") or ""),
      f"{r.status_code} {(r.get_json() or {}).get('message')}")

r = cli.post("/api/backtest/compare-groups", headers=H,
             json={"name": "p11 正式组", "run_ids": [r1, r2]})
check("重名 → 409 且提示换名字",
      r.status_code == 409 and "已存在" in ((r.get_json() or {}).get("message") or ""),
      f"{r.status_code} {(r.get_json() or {}).get('message')}")

r = cli.post("/api/backtest/compare-groups", headers=H,
             json={"name": "p11 api 组", "run_ids": [r1, r2], "note": "api 建的"})
j = r.get_json() or {}
check("合法创建 → 201", r.status_code == 201, str(r.status_code))
api_gid = j.get("id")
created_groups.append(api_gid)

r = cli.get("/api/backtest/compare-groups")
j = r.get_json() or {}
items = j.get("items") or []
mine = [x for x in items if x["id"] in created_groups]
check("列表 200 且包含刚建的组", r.status_code == 200 and len(mine) >= 2, f"{len(items)} 条")
check("列表项带 alive/missing/selectable",
      all(k in (mine[0] if mine else {}) for k in ("alive", "missing", "selectable")),
      str(sorted((mine[0] if mine else {}).keys())))
lost = [x for x in items if x["id"] == gid]
check("成员失效的组仍可列出（missing 非空、selectable 视存活数）",
      bool(lost) and lost[0]["missing"] == [r3], str(lost[0]["missing"] if lost else None))
check("列表给出 min/max 约束", j.get("min") == 2 and j.get("max") == 5,
      f"min={j.get('min')} max={j.get('max')}")

r = cli.get(f"/api/backtest/compare-groups/{api_gid}")
j = r.get_json() or {}
check("一键展开 → 200 且直接带 compare 数据",
      r.status_code == 200 and len(j.get("runs") or []) == 2, str(r.status_code))
check("展开结果含 diffs / equity 区块",
      "diffs" in j and "equity" in j, str(sorted(j.keys())))
check("展开结果含 group 元信息", (j.get("group") or {}).get("name") == "p11 api 组")

r = cli.get(f"/api/backtest/compare-groups/{gid}")
j = r.get_json() or {}
# 3 个成员死 1 个 → 仍剩 2 个，够对比：应当正常返回，同时如实带上 missing
check("有成员失效但存活 >=2 → 仍可对比（200）", r.status_code == 200, str(r.status_code))
check("对比结果如实带出失效成员 id",
      j.get("missing") == [r3] and len(j.get("runs") or []) == 2,
      f"missing={j.get('missing')} runs={len(j.get('runs') or [])}")

# 真正"存活不足"：2 个成员的组死掉 1 个 → 只剩 1 个，必须拒绝并点名
r4 = mk_run("d")
created_runs.append(r4)
thin = D.save_compare_group("p11 瘦组", [r1, r4])
created_groups.append(thin)
with D.get_conn() as conn:
    D._exec(conn, "DELETE FROM bt_runs WHERE id=%s", (r4,))
created_runs.remove(r4)
r = cli.get(f"/api/backtest/compare-groups/{thin}")
j = r.get_json() or {}
check("存活不足的组 → 409 且点名失效 id",
      r.status_code == 409 and j.get("error") == "not_enough_runs"
      and str(r4) in (j.get("message") or ""),
      f"{r.status_code} {j.get('message')}")

r = cli.patch(f"/api/backtest/compare-groups/{api_gid}", headers=H,
              json={"note": "改过备注"})
check("PATCH 改备注 → 200", r.status_code == 200
      and (r.get_json() or {}).get("group", {}).get("note") == "改过备注", str(r.status_code))

r = cli.delete(f"/api/backtest/compare-groups/{api_gid}", headers=H)
check("DELETE → 200", r.status_code == 200, str(r.status_code))
check("重复 DELETE → 404",
      cli.delete(f"/api/backtest/compare-groups/{api_gid}", headers=H).status_code == 404)
created_groups.remove(api_gid)

# ============================================================
# 清理：只删自己造的
# ============================================================
with D.get_conn() as conn:
    for g in created_groups:
        D._exec(conn, "DELETE FROM bt_compare_groups WHERE id=%s", (g,))
    for rid in created_runs:
        D._exec(conn, "DELETE FROM bt_runs WHERE id=%s", (rid,))
    D._exec(conn, "DELETE FROM users WHERE username=%s", (PROBE_USER,))
print("\n已清理测试对比组、测试任务与临时账号。")

print("=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print("全部通过：对比组 CRUD、重名提示、失效成员标注、一键展开 均正常。")
print("=" * 72)
