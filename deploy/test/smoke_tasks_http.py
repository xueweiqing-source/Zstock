#!/usr/bin/env python3
"""§9.3 任务状态页真实 HTTP 联调（生产 web 进程 + 生产库）

与 verify_backtest_async.py（test client + 测试库）互补：这里打真实端口，
验证任务状态页所依赖的数据链路端到端成立 —— 记录真实落库、队列真实计数、
手动重跑真实起子进程并写回终态、限流真实按任务生效。

安全约束：
- 只触发 requeue_backtests（纯 DAO，把卡住的 running 重置为 pending，不改结果数据）
  与 sync_calendar（幂等 upsert 日历，本就是每周定时任务）
- 不触发 run_pipeline（会真实重算预测并入库）、不触发 sync_stock_master（全量外网拉取）
- **不动 admin 账号**：生产口令可能已在页面内改过（库是唯一权威，环境变量不再匹配），
  这里自建临时账号 __smoke_tasks__ 登录，finally 删除。绝不重置真实管理员口令。
- 不删任何业务数据；触发的任务在 5 分钟限流窗口内自然冷却

用法：
    docker compose exec -T web python deploy/test/smoke_tasks_http.py
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, "/app")

import requests  # noqa: E402

import db as D  # noqa: E402

BASE = os.environ.get("SF_SMOKE_BASE", "http://127.0.0.1:8501").rstrip("/")
S = requests.Session()
S.trust_env = False          # 本机代理会吞回环请求
PASS, FAIL = [], []

SMOKE_USER = "__smoke_tasks__"
SMOKE_PW = "SmokeTasks_2026_pwd"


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


def wait_cooldown(name):
    """限流已落库持久化：上一轮触发仍在 5 分钟窗口内时本轮会被 429。

    这是**正确行为**，脚本不绕过限流、也不跳过验证，而是等窗口自然到期再触发，
    保证可重复运行。等待会打印出来，不静默。
    """
    left = (call("GET", "/api/tasks")[1].get("cooldown_left") or {}).get(name, 0)
    if left <= 0:
        return
    print(f"      · {name} 仍在限流窗口内（{left}s），等待到期后触发…")
    for _ in range(left + 5):
        time.sleep(1)
        if (call("GET", "/api/tasks")[1].get("cooldown_left") or {}).get(name, 0) <= 0:
            return


def main() -> int:
    # 自建临时账号（不碰 admin）；先清残留再建，保证可重复运行
    drop_smoke_user()
    D.upsert_user(SMOKE_USER, D._hash_password(SMOKE_PW),
                  note="§9.3 联调临时账号（脚本结束自动删除）", must_change=0)
    try:
        return run()
    finally:
        drop_smoke_user()


def run() -> int:
    sc, d = call("POST", "/api/login",
                 {"username": SMOKE_USER, "password": SMOKE_PW})
    csrf = d.get("csrf_token")
    check("生产登录（临时账号）", sc == 200 and bool(csrf), str(sc))
    if not csrf:
        return 1

    # ---- A 页面数据契约 ----
    sc, d = call("GET", "/api/tasks")
    check("GET /api/tasks 200", sc == 200, str(sc))
    check("六段契约齐全",
          all(k in d for k in ("logs", "backtest_queue", "whitelist", "tasks",
                               "log_labels", "cooldown_sec", "cooldown_left")),
          str(list(d)))
    wl = d.get("whitelist") or []
    check("白名单四项（含 dao 类 requeue）",
          set(wl) == {"run_pipeline", "sync_calendar", "sync_stock_master", "requeue_backtests"},
          str(wl))
    tasks = d.get("tasks") or []
    check("tasks 元信息与白名单一一对应",
          {x["name"] for x in tasks} == set(wl), str([x.get("name") for x in tasks]))
    check("每项带中文 label / kind / note",
          all(x.get("label") and x.get("kind") in ("subprocess", "dao") and x.get("note")
              for x in tasks), str(tasks)[:200])
    check("cooldown_sec=300（前端文案据此渲染）", d.get("cooldown_sec") == 300,
          str(d.get("cooldown_sec")))

    # 队列计数必须与库里真实 GROUP BY 一致，不能是前端编的
    with D.get_conn() as conn:
        rows = D._rows(D._exec(conn, "SELECT status, COUNT(*) AS n FROM bt_runs GROUP BY status"))
    real_q = {r["status"]: int(r["n"]) for r in rows}
    check("backtest_queue 与库内真实计数一致", d.get("backtest_queue") == real_q,
          f"api={d.get('backtest_queue')} db={real_q}")

    # ---- B 记录字段与筛选 ----
    logs = d.get("logs") or []
    check("默认返回记录（limit 30 上限）", len(logs) <= 30, str(len(logs)))
    if logs:
        r0 = logs[0]
        check("记录含页面所需五字段",
              all(k in r0 for k in ("task_name", "started_at", "status", "duration_sec", "message")),
              str(list(r0)))
        check("时间已序列化为字符串（SafeJSONProvider）",
              isinstance(r0.get("started_at"), str), str(type(r0.get("started_at"))))
        check("状态在四态枚举内",
              all(x.get("status") in ("running", "succeeded", "failed", "skipped") for x in logs),
              str({x.get("status") for x in logs}))
        check("终态记录有耗时",
              all(x.get("duration_sec") is not None for x in logs
                  if x.get("status") in ("succeeded", "failed", "skipped")),
              str([(x.get("status"), x.get("duration_sec")) for x in logs][:5]))
        check("记录按开始时间倒序",
              [x["started_at"] for x in logs] == sorted([x["started_at"] for x in logs], reverse=True),
              str([x["started_at"] for x in logs][:4]))

    sc, d1 = call("GET", "/api/tasks?limit=3")
    check("limit=3 真实生效", sc == 200 and len(d1.get("logs") or []) <= 3,
          str(len(d1.get("logs") or [])))
    sc, d2 = call("GET", "/api/tasks?task_name=__definitely_not_exist__")
    check("不存在任务名筛选返回空", sc == 200 and d2.get("logs") == [], str(d2.get("logs"))[:120])

    # ---- C 非白名单拒绝（安全边界）----
    sc, d3 = call("POST", "/api/tasks/rm_-rf/run", {}, csrf)
    check("非白名单任务 400", sc == 400, str(sc))
    check("拒绝消息列出可选项", "不支持的任务" in (d3.get("message") or ""), str(d3))
    sc, _ = call("POST", "/api/tasks/run_pipeline/run", {})   # 不带 CSRF
    check("缺 CSRF 被拒（403）", sc == 403, str(sc))

    # ---- D dao 类手动重跑：真实改库 + 真实限流 ----
    wait_cooldown("requeue_backtests")
    sc, d4 = call("POST", "/api/tasks/requeue_backtests/run", {}, csrf)
    check("requeue 触发 200（同步返回）", sc == 200, str(sc))
    check("返回真实重排队条数", isinstance(d4.get("requeued"), int), str(d4))
    check("消息含条数", "重新排队" in (d4.get("message") or ""), str(d4))

    sc, d5 = call("POST", "/api/tasks/requeue_backtests/run", {}, csrf)
    check("同任务二次触发 429", sc == 429, str(sc))
    check("429 带 throttled 与剩余秒数",
          d5.get("throttled") is True and "后再试" in (d5.get("message") or ""), str(d5))

    sc, d6 = call("GET", "/api/tasks")
    left = d6.get("cooldown_left") or {}
    check("cooldown_left 含刚触发任务且 >0", left.get("requeue_backtests", 0) > 0, str(left))
    # 按任务隔离：拿一个本轮确定没触发过的任务比对（sync_calendar 可能还在上轮冷却中，
    # 限流现在落库持久化，重复运行脚本时它本来就该还在窗口内）
    check("限流按任务而非全局（未触发任务不受牵连）",
          "run_pipeline" not in left and "sync_stock_master" not in left, str(left))
    # dao 类也要留痕（否则限流无从落库判定）
    sc, dq = call("GET", "/api/tasks?task_name=manual_requeue_backtests")
    qlogs = dq.get("logs") or []
    check("dao 类手动触发写 task_logs", any(x.get("id") == d4.get("task_id") for x in qlogs),
          str(qlogs)[:160])
    check("dao 类记录为 succeeded 且含 requeued",
          any(x.get("status") == "succeeded" and "requeued=" in (x.get("message") or "")
              for x in qlogs), str(qlogs)[:200])

    # 限流必须扛住 worker 重启：gunicorn --max-requests 10，打十几个请求就会重启，
    # 纯内存限流此时会被无声绕过。这里刻意打满请求再验，确认仍以库为准。
    for _ in range(16):
        call("GET", "/api/tasks?limit=1")
    sc, d6b = call("POST", "/api/tasks/requeue_backtests/run", {}, csrf)
    check("打满 max-requests 触发 worker 重启后仍限流 429", sc == 429, str(sc))
    sc, d6c = call("GET", "/api/tasks")
    check("重启后 cooldown_left 仍在（落库判定）",
          (d6c.get("cooldown_left") or {}).get("requeue_backtests", 0) > 0,
          str(d6c.get("cooldown_left")))

    # ---- E 子进程类手动重跑：真实起进程 + 真实写回终态 ----
    wait_cooldown("sync_calendar")
    sc, d7 = call("POST", "/api/tasks/sync_calendar/run", {}, csrf)
    check("sync_calendar 触发 202（后台启动）", sc == 202, str(sc))
    check("返回 task_id 供追踪", isinstance(d7.get("task_id"), int), str(d7))
    tid = d7.get("task_id")
    if tid:
        check("启动即写 running 记录",
              any(x.get("id") == tid and x.get("status") == "running"
                  for x in (call("GET", "/api/tasks?task_name=manual_sync_calendar")[1].get("logs") or [])),
              str(tid))

        # 等子进程跑完（日历同步真实走外网，给足时间；超时如实标注不假装成功）
        final = None
        for _ in range(60):
            time.sleep(2)
            rows = D.recent_task_logs("manual_sync_calendar", 5)
            hit = [x for x in rows if x["id"] == tid]
            if hit and hit[0]["status"] != "running":
                final = hit[0]
                break
        check("子进程终态真实写回 task_logs", final is not None,
              "120s 内未结束（外网慢或失败，见 message）")
        if final:
            check("终态为 succeeded/failed 之一",
                  final["status"] in ("succeeded", "failed"), str(final["status"]))
            check("终态带耗时", final.get("duration_sec") is not None, str(final.get("duration_sec")))
            check("终态带输出摘要（非空）", bool(final.get("message")), str(final.get("message"))[:120])
            check("摘要首行带 exit code（列表页一眼判成败）",
                  (final.get("message") or "").startswith("exit="),
                  str(final.get("message"))[:80])
            check("摘要含真实同步输出（市场口径）",
                  "交易日历同步" in (final.get("message") or ""),
                  str(final.get("message"))[:160])
            print(f"      · sync_calendar 实际结果：{final['status']} / "
                  f"{final.get('duration_sec')}s / {str(final.get('message'))[:100]}")

    # ---- F 定时任务留痕（sync_calendar 本轮补的日志）----
    sc, d8 = call("GET", "/api/tasks?task_name=sync_calendar")
    check("定时任务名 sync_calendar 可查（本轮补留痕）", sc == 200, str(sc))
    labels = d8.get("log_labels") or {}
    check("log_labels 覆盖 sync_calendar 定时与手动两种名字",
          "sync_calendar" in labels and "manual_sync_calendar" in labels, str(list(labels)))

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())