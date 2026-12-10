#!/usr/bin/env python3
"""§9.1 LLM 调用统计 + 首页引擎标注 真实 HTTP 联调（生产 web 进程 + 生产库）

与 verify_llm_stats.py（test client + 测试库 + 假 HTTP 层）互补：这里打真实端口，
验证统计与标注所依赖的数据链路端到端成立 —— 统计来自真实落库记录、
/api/predictions 真实下发本期引擎、连通性测试真实留痕且不污染研判口径。

安全约束：
- **不动 admin 账号**：生产口令可能已在页面内改过（库是唯一权威），
  自建临时账号 __smoke_llm__ 登录，finally 删除。绝不重置真实管理员口令。
- **不改 LLM 配置**：不写 app_config.json，不打开/关闭生产 LLM 开关。
  连通性测试用一个**必然连不上的本地地址**（127.0.0.1:9），既验证失败留痕
  的真实路径，又不会把生产密钥发去任何外部服务、不产生真实费用。
- **不删业务数据**：脚本只删自己写入的 llm_calls 记录（按本轮 id 精确删）。
- 不触发任何流水线重跑。

用法：
    docker compose exec -T web python deploy/test/smoke_llm_stats_http.py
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

SMOKE_USER = "__smoke_llm__"
SMOKE_PW = "SmokeLlm_2026_pwd"
CREATED_IDS = []             # 本轮自己造的 llm_calls id，结束时精确删除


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


def cleanup_calls():
    """只删本轮自己写入的记录，不动生产已有的调用历史。"""
    if not CREATED_IDS:
        return
    try:
        with D.get_conn() as conn:
            ph = ",".join(["%s"] * len(CREATED_IDS))
            D._exec(conn, f"DELETE FROM llm_calls WHERE id IN ({ph})", tuple(CREATED_IDS))
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] 测试调用记录清理失败，id={CREATED_IDS}：{e}")


def snapshot_ids():
    with D.get_conn() as conn:
        return {int(r["id"]) for r in D._rows(D._exec(conn, "SELECT id FROM llm_calls"))}


def main() -> int:
    drop_smoke_user()
    D.upsert_user(SMOKE_USER, D._hash_password(SMOKE_PW),
                  note="§9.1 联调临时账号（脚本结束自动删除）", must_change=0)
    try:
        return run()
    finally:
        cleanup_calls()
        drop_smoke_user()


def run() -> int:
    sc, d = call("POST", "/api/login", {"username": SMOKE_USER, "password": SMOKE_PW})
    csrf = d.get("csrf_token")
    check("生产登录（临时账号）", sc == 200 and bool(csrf), str(sc))
    if not csrf:
        return 1

    # ---- A 统计接口契约 ----
    print("\n[A] /api/settings/llm/stats 契约")
    sc, d = call("GET", "/api/settings/llm/stats")
    check("GET 统计 200", sc == 200, str(sc))
    for k in ("days", "groups", "recent", "errors", "business", "state",
              "state_note", "model", "fallback_note", "kind_labels"):
        check(f"返回含 {k}", k in d)
    check("默认 30 天窗口", d.get("days") == 30, str(d.get("days")))
    check("state 是三种合法值之一",
          d.get("state") in ("enabled", "disabled", "incomplete"), str(d.get("state")))
    check("降级说明提到规则叙事与标注",
          "规则" in (d.get("fallback_note") or "") and "标注" in (d.get("fallback_note") or ""),
          str(d.get("fallback_note")))
    biz = d.get("business") or {}
    for k in ("total", "ok_count", "used_count", "success_rate", "used_rate", "avg_sec", "last_at"):
        check(f"business 含 {k}", k in biz)

    sc, d7 = call("GET", "/api/settings/llm/stats?days=7")
    check("days=7 生效", d7.get("days") == 7, str(d7.get("days")))
    sc, dbad = call("GET", "/api/settings/llm/stats?days=abc")
    check("days 非法回落 30", dbad.get("days") == 30, str(dbad.get("days")))
    sc, dcap = call("GET", "/api/settings/llm/stats?days=99999")
    check("days 上限 365", dcap.get("days") == 365, str(dcap.get("days")))

    # ---- B 统计与库内真实记录逐值对账 ----
    print("\n[B] 统计与库内记录对账（不是前端编的数）")
    with D.get_conn() as conn:
        rows = D._rows(D._exec(conn, """
            SELECT COUNT(*) AS total, SUM(ok=1) AS okc, SUM(used=1) AS usedc,
                   AVG(duration_sec) AS avg_sec
              FROM llm_calls
             WHERE kind <> 'connectivity_test'
               AND created_at >= NOW() - INTERVAL 30 DAY"""))
    real = rows[0]
    rt = int(real["total"] or 0)
    check("business.total 与库内一致", biz.get("total") == rt,
          f"api={biz.get('total')} db={rt}")
    ro = int(real["okc"] or 0)
    check("business.ok_count 与库内一致", biz.get("ok_count") == ro,
          f"api={biz.get('ok_count')} db={ro}")
    exp_rate = round(ro * 100.0 / rt, 1) if rt else None
    check("成功率按真实记录算", biz.get("success_rate") == exp_rate,
          f"api={biz.get('success_rate')} expect={exp_rate}")
    if real["avg_sec"] is not None:
        check("平均耗时与库内一致",
              abs(float(biz.get("avg_sec") or 0) - float(real["avg_sec"])) < 0.02,
              f"api={biz.get('avg_sec')} db={real['avg_sec']}")
    else:
        check("无耗时记录时给 None（不假报 0）", biz.get("avg_sec") is None)
    if rt == 0:
        check("无记录时成功率为 None（不假报 0%）", biz.get("success_rate") is None)

    # ---- C 连通性测试真实留痕（用必然失败的本地地址，不打外网） ----
    print("\n[C] 连通性测试真实留痕")
    before = snapshot_ids()
    sc, d = call("POST", "/api/settings", csrf=csrf, body={
        "action": "test_llm",
        "llm_api_base": "http://127.0.0.1:9/v1",     # discard 端口，必然连不上
        "llm_api_key": "sk-smoke-not-a-real-key-000000",
        "llm_model": "smoke-probe-model",
    })
    check("测试接口 200（业务失败也走 200）", sc == 200, str(sc))
    check("连不上如实 ok=False", d.get("ok") is False, str(d))
    check("失败消息可读", bool(d.get("message")), str(d.get("message")))
    after = snapshot_ids()
    new_ids = sorted(after - before)
    CREATED_IDS.extend(new_ids)
    check("测试确实写入了一条调用记录", len(new_ids) == 1, str(new_ids))
    if new_ids:
        with D.get_conn() as conn:
            row = D._rows(D._exec(conn, "SELECT * FROM llm_calls WHERE id=%s", (new_ids[0],)))[0]
        check("kind=connectivity_test", row["kind"] == "connectivity_test", str(row["kind"]))
        check("ok=0（真实失败）", row["ok"] == 0)
        check("model 记的是请求值", row["model"] == "smoke-probe-model", str(row["model"]))
        check("耗时为实测正数", row["duration_sec"] is not None and float(row["duration_sec"]) >= 0,
              str(row["duration_sec"]))
        check("error 有真实原因", bool(row["error"]), str(row["error"]))
        check("error 不含密钥", "sk-smoke" not in (row["error"] or ""), str(row["error"]))

    sc, d2 = call("GET", "/api/settings/llm/stats")
    biz2 = d2.get("business") or {}
    check("测试记录不进研判口径（total 不变）", biz2.get("total") == biz.get("total"),
          f"{biz.get('total')} -> {biz2.get('total')}")
    g = {x["kind"]: x for x in (d2.get("groups") or [])}
    check("分组里可见连通性测试", "connectivity_test" in g, str(list(g)))
    if "connectivity_test" in g:
        check("测试组失败数已计入", g["connectivity_test"]["fail_count"] >= 1,
              str(g["connectivity_test"]))
    check("最近调用列表含本次探针",
          any(r.get("model") == "smoke-probe-model" for r in (d2.get("recent") or [])),
          str(d2.get("recent"))[:200])

    # ---- D 首页引擎来源真实下发 ----
    print("\n[D] /api/predictions 引擎来源")
    sc, runs_d = call("GET", "/api/runs")
    check("GET /api/runs 200", sc == 200, str(sc))
    runs = runs_d.get("runs") or []
    check("生产库有运行期", len(runs) > 0, str(len(runs)))
    if runs:
        latest = runs[0]
        rid = latest["run_id"]
        check("最新期带 engine 字段（可为 NULL）", "engine" in latest, str(list(latest))[:200])
        sc, pd = call("GET", "/api/predictions?run_id=" + rid)
        check("GET /api/predictions 200", sc == 200, str(sc))
        run = pd.get("run") or {}
        for k in ("engine", "llm_used", "engine_note"):
            check(f"预测接口下发 {k}", k in run, str(list(run)))
        with D.get_conn() as conn:
            db_run = D._rows(D._exec(conn,
                "SELECT engine, llm_used, engine_note FROM runs WHERE run_id=%s", (rid,)))[0]
        check("engine 与库内一致", run.get("engine") == db_run["engine"],
              f"api={run.get('engine')} db={db_run['engine']}")
        dbu = db_run["llm_used"]
        check("llm_used 与库内一致", run.get("llm_used") == dbu,
              f"api={run.get('llm_used')} db={dbu}")
        check("engine_note 与库内一致", run.get("engine_note") == db_run["engine_note"])
        # 历史期必须保持 NULL，不能被回填成 rule
        with D.get_conn() as conn:
            n_null = D._rows(D._exec(conn,
                "SELECT COUNT(*) AS n FROM runs WHERE engine IS NULL"))[0]["n"]
        print(f"      · 库内 engine 为 NULL 的期数：{n_null}（历史期/非交易日，如实未记录）")
        check("三态取值合法（rule / llm: / None）",
              run.get("engine") is None or run.get("engine") == "rule"
              or str(run.get("engine")).startswith("llm:"), str(run.get("engine")))

    # ---- E 鉴权 ----
    print("\n[E] 鉴权")
    # 必须用不带 cookie 的新会话：S 已登录，复用它会拿到 200（那是正确行为）
    anon = requests.Session()
    anon.trust_env = False
    r = anon.get(BASE + "/api/settings/llm/stats", timeout=30)
    check("未登录访问统计 401", r.status_code == 401, str(r.status_code))
    r2 = S.get(BASE + "/api/settings/llm/stats", timeout=30)
    check("已登录会话仍可访问（对照）", r2.status_code == 200, str(r2.status_code))
    anon.close()

    print(f"\n通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for n in FAIL:
            print("  - " + n)
        return 1
    print("§9.1 LLM 统计与引擎标注真实 HTTP 联调全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())