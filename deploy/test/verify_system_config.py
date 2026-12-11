#!/usr/bin/env python3
"""M4 系统配置验收（PRD §9.2）

覆盖：
A. 配置纯函数：默认值 / 坏文件回落 / 区间与类型 / 部分保存合并 /
   llm 节互不覆盖 / 未知源名放行
B. API：鉴权 401 / CSRF 403 / GET 契约（system/defaults/limits/只读调度）/
   各非法分支 422 / 部分保存 200 / llm 节不丢
C. 刷新间隔真实下发：indices.index_cards（交易=配置值 / 休市=0）、
   watchlist_quotes（交易=配置值 / 休市 30 / TTL=min(3, refresh-2) 联动）
D. 新闻调度与保留：collect 新鲜度门槛取配置、cleanup 天数取配置（DB 实测）、
   面板 refetch_seconds 取配置
E. 回测保留修剪：只删终态、pending/running 永不删、子表 CASCADE、
   finished_at 倒序保留、worker 按配置修剪
F. 数据源开关：18 个 provider 出口全部挂 source_gate，摘除后短路返回
   约定空值、**零外网请求、零熔断计数**、重启用即恢复

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_system_config.py
"""
from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_system_config.py")

# 必须强制置 0（不能 setdefault）：容器里 SF_NEWS_SCHEDULER=1，create_app() 会起
# 常驻拉取线程，它与 D 段手动调 N.collect() 抢 _LAST_COLLECT/_LAST_REPORT，
# 导致「新鲜度门槛」等 4-5 项随机失败。验收要独占这两个全局态。
os.environ["SF_NEWS_SCHEDULER"] = "0"
os.environ.setdefault("SF_ADMIN_USER", "admin")
os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []

# 验收专用的临时账号（P1-6）：绝不为了"拿到一个有权限的会话"去清空 users 表
_PROBE, _PW = "zz_syscfg_probe", "SysCfg_2026"


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:  # noqa: PLR0915
    import config as C
    import db as D

    D.init_db()

    # app_config.json 是共享文件：先备份，结束时原样恢复（不碰 llm 真实配置）
    backup = (C.APP_CONFIG_PATH.read_bytes()
              if C.APP_CONFIG_PATH.exists() else None)

    def write_raw(text):
        C.DATA_DIR.mkdir(parents=True, exist_ok=True)
        C.APP_CONFIG_PATH.write_text(text, encoding="utf-8")

    def write_full(full):
        write_raw(json.dumps(full, ensure_ascii=False))

    try:
        # ==========================================================
        print("\nA. 配置纯函数（load / validate / save / source_enabled）")
        # ==========================================================
        if C.APP_CONFIG_PATH.exists():
            C.APP_CONFIG_PATH.unlink()
        cfg = C.load_system_config()
        check("无文件回落默认", cfg == C.DEFAULT_SYSTEM, str(cfg))
        check("默认四源全开", all(cfg["sources_enabled"].values()))

        write_raw("{broken json")
        check("坏 JSON 回落默认（服务不因此起不来）",
              C.load_system_config() == C.DEFAULT_SYSTEM)
        write_raw("[1,2]")
        check("非对象回落默认", C.load_system_config() == C.DEFAULT_SYSTEM)
        write_full({"system": "oops"})
        check("system 节非 dict 回落默认", C.load_system_config() == C.DEFAULT_SYSTEM)
        write_full({"system": {"index_refresh_sec": 99999, "watch_refresh_sec": "8",
                               "news_keep_days": True,
                               "sources_enabled": {"eastmoney": "yes", "sina": False}}})
        cfg = C.load_system_config()
        check("越界/字符串/布尔数值全部回落默认",
              cfg["index_refresh_sec"] == 10 and cfg["watch_refresh_sec"] == 5
              and cfg["news_keep_days"] == 7, str(cfg))
        check("开关非布尔忽略、未知源忽略",
              cfg["sources_enabled"] == C.DEFAULT_SYSTEM["sources_enabled"])

        v = C.validate_system_config
        check("合法全量校验通过", v(copy.deepcopy(C.DEFAULT_SYSTEM)) == [])
        check("空对象合法（部分保存语义）", v({}) == [])
        check("下界合法", v({"index_refresh_sec": 5, "watch_refresh_sec": 3,
                             "news_interval_sec": 60, "news_keep_days": 1,
                             "bt_keep_runs": 10}) == [])
        check("上界合法", v({"index_refresh_sec": 300, "watch_refresh_sec": 300,
                             "news_interval_sec": 3600, "news_keep_days": 90,
                             "bt_keep_runs": 10000}) == [])
        check("低于下界拒绝", any("5~300" in e for e in v({"index_refresh_sec": 4})))
        check("高于上界拒绝", any("3~300" in e for e in v({"watch_refresh_sec": 301})))
        check("小数值拒绝", bool(v({"index_refresh_sec": 10.5})))
        check("字符串拒绝", bool(v({"news_interval_sec": "300"})))
        check("布尔冒充数值拒绝", bool(v({"bt_keep_runs": True})))
        check("开关非布尔拒绝", bool(v({"sources_enabled": {"ths": 1}})))
        check("未知源拒绝", any("未知数据源" in e for e in v({"sources_enabled": {"sina": True}})))
        check("开关非对象拒绝", bool(v({"sources_enabled": [1]})))
        check("未知配置项拒绝（cron 不可写）",
              any("未知配置项" in e for e in v({"sync_time": "08:00"})))
        check("非对象入参拒绝", bool(v([1, 2])))

        write_full({"llm": {"enabled": True, "api_key": "KEEP_ME",
                            "api_base": "https://x", "model": "m"}})
        saved = C.save_system_config({"index_refresh_sec": 20})
        check("部分保存：改项生效", saved["index_refresh_sec"] == 20)
        check("部分保存：未提交项保持默认", saved["watch_refresh_sec"] == 5)
        full = json.loads(C.APP_CONFIG_PATH.read_text(encoding="utf-8"))
        check("llm 节不被覆盖", full["llm"]["api_key"] == "KEEP_ME")
        saved = C.save_system_config({"sources_enabled": {"ths": False}})
        check("开关部分保存：只动 ths",
              saved["sources_enabled"]["ths"] is False
              and saved["sources_enabled"]["eastmoney"] is True)
        check("source_enabled 现读文件", C.source_enabled("ths") is False
              and C.source_enabled("eastmoney") is True)
        check("未知源名默认放行", C.source_enabled("brand_new_src") is True)
        try:
            C.save_system_config({"index_refresh_sec": 1})
            check("非法保存抛 ValueError", False)
        except ValueError:
            check("非法保存抛 ValueError", True)
        check("非法保存不落盘", C.load_system_config()["index_refresh_sec"] == 20)

        # ==========================================================
        print("\nB. API（鉴权 / CSRF / GET 契约 / 422 分支 / 部分保存）")
        # ==========================================================
        from app import create_app
        from app.security import _login_guard
        _login_guard.clear()
        # **只造自己的临时账号，绝不整表清空 users**（P1-6）。
        # 原实现在这里 `DELETE FROM users` + 重建 admin，等于把真实账号连根拔掉；
        # `_guard.require_test_db()` 虽能拦测试库以外的库，但 `SF_TEST_ALLOW_PROD=1`
        # 一放行就会在业务库上执行 —— 2026-12-11 评估时确实踩到过：
        # 真实 admin 口令被改成 SysCfg_2026、其它账号被删。
        # 验收要的是"有管理员权限的会话"，不是"库里只有一个账号"。
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users WHERE username=%s", (_PROBE,))
        D.upsert_user(_PROBE, D._hash_password(_PW),
                      note="系统配置验收临时账号", must_change=0)

        app = create_app()
        cli = app.test_client()
        anon = app.test_client()
        check("未登录 GET → 401",
              anon.get("/api/settings/system").status_code == 401)
        check("未登录 POST → 401",
              anon.post("/api/settings/system", json={}).status_code == 401)
        r = cli.post("/api/login", json={"username": _PROBE, "password": _PW})
        csrf = (r.get_json() or {}).get("csrf_token", "")
        check("登录成功", r.status_code == 200 and bool(csrf), str(r.status_code))
        H = {"X-CSRF-Token": csrf}
        check("无 CSRF POST → 403",
              cli.post("/api/settings/system", json={"index_refresh_sec": 15}).status_code == 403)
        check("错误 CSRF → 403",
              cli.post("/api/settings/system", json={"index_refresh_sec": 15},
                       headers={"X-CSRF-Token": "bogus"}).status_code == 403)

        r = cli.get("/api/settings/system")
        j = r.get_json() or {}
        check("GET 200 且四块齐全",
              r.status_code == 200 and all(k in j for k in
              ("system", "defaults", "limits", "schedules", "schedule_note")))
        check("GET system 与现读一致", j.get("system") == C.load_system_config())
        check("limits 覆盖全部 5 个数值项",
              set(j.get("limits") or {}) == set(C.SYSTEM_LIMITS))
        sched = j.get("schedules") or []
        # 2.0 整改 P0-2：调度从宿主机 crontab 迁入 worker 内置线程，时刻成为**可编辑配置**
        # （原断言"三条 cron + 明示不可编辑"是旧契约，已随实现一起废止）
        check("调度清单含 6 条定时任务", len(sched) == 6
              and all(s.get("managed_by") == "worker 内置调度（容器内）" for s in sched))
        check("调度项含时刻与开关字段",
              all(s.get("time") and "enabled" in s for s in sched))
        check("调度说明明示容器内调度、可改即时生效",
              "worker 内置调度" in (j.get("schedule_note") or "")
              and "无需重启" in (j.get("schedule_note") or ""))
        check("系统配置含全部 sched_* 键",
              all(k in (j.get("system") or {}) for k in C.SYSTEM_TIME_KEYS)
              and "sched_enabled" in (j.get("system") or {}))

        for name, payload in [
            ("越界", {"index_refresh_sec": 1}),
            ("字符串", {"watch_refresh_sec": "5"}),
            ("未知源", {"sources_enabled": {"bloomberg": True}}),
            ("未知配置项", {"pipeline_time": "22:00"}),
            # 新增：时刻型与星期型的校验（P0-2 引入）
            ("时刻越界", {"sched_pipeline": "25:99"}),
            ("时刻格式错", {"sched_settle": "1510"}),
            ("星期越界", {"sched_calendar_weekday": 9}),
            ("开关非布尔", {"sched_enabled": "yes"}),
        ]:
            r = cli.post("/api/settings/system", json=payload, headers=H)
            j = r.get_json() or {}
            check(f"非法({name}) → 422 + errors 列表",
                  r.status_code == 422 and j.get("error") == "validation_failed"
                  and isinstance(j.get("errors"), list) and j["errors"],
                  f"{r.status_code} {j}")
        r = cli.post("/api/settings/system", json={"watch_refresh_sec": 8,
                     "sources_enabled": {"rss": False}}, headers=H)
        j = r.get_json() or {}
        check("部分保存 → 200 回完整配置",
              r.status_code == 200 and j.get("ok") is True
              and j["system"]["watch_refresh_sec"] == 8
              and j["system"]["sources_enabled"]["rss"] is False
              and j["system"]["sources_enabled"]["tencent"] is True)
        check("保存响应说明即时生效", "无需重启" in (j.get("message") or ""))
        full = json.loads(C.APP_CONFIG_PATH.read_text(encoding="utf-8"))
        check("API 保存后 llm 节仍在", full.get("llm", {}).get("api_key") == "KEEP_ME")

        # ==========================================================
        print("\nC. 刷新间隔真实下发（indices / watchlist_quotes）")
        # ==========================================================
        from services import indices as IX
        from services import providers as S
        from services import watchlist_quotes as WQ

        orig_ov = S.fetch_market_overview
        S.fetch_market_overview = lambda: {
            "fetched_at": C.now_bj().strftime("%Y-%m-%d %H:%M:%S"),
            "is_stale": False, "ttl": 3,
            "a_shares": {"indices": [{"name": "上证指数", "code": "000001",
                                      "price": 3600.0, "change": 10.0,
                                      "change_pct": 0.28}],
                         "turnover": {}, "breadth": {}},
        }
        orig_sess = IX.SS.market_session
        try:
            C.save_system_config({"index_refresh_sec": 25})
            IX.SS.market_session = lambda m, now=None: {
                "status": "TRADING", "phase": "MORNING", "is_trading": True,
                "calendar_verified": True}
            cards = IX.index_cards(["a_shares"])
            check("指数：交易中 refresh_interval=配置 25",
                  cards["refresh_interval"] == 25, str(cards["refresh_interval"]))
            C.save_system_config({"index_refresh_sec": 40})
            check("指数：改配置后下一次装配即 40（无需重启）",
                  IX.index_cards(["a_shares"])["refresh_interval"] == 40)
            IX.SS.market_session = lambda m, now=None: {
                "status": "CLOSED", "phase": "AFTER_CLOSE", "is_trading": False,
                "calendar_verified": True}
            check("指数：全休市 refresh_interval=0",
                  IX.index_cards(["a_shares"])["refresh_interval"] == 0)
        finally:
            S.fetch_market_overview = orig_ov
            IX.SS.market_session = orig_sess

        orig_any = WQ.SS.any_trading
        orig_raw = WQ._fetch_raw
        WQ._fetch_raw = lambda pairs: {}
        try:
            C.save_system_config({"watch_refresh_sec": 5})
            WQ.SS.any_trading = lambda keys, now=None: True
            pk = WQ.get_watchlist_quotes([("SH", "600519")])
            check("自选：交易中 next_refresh_sec=5", pk["next_refresh_sec"] == 5)
            C.save_system_config({"watch_refresh_sec": 12})
            pk = WQ.get_watchlist_quotes([("SH", "600519")])
            check("自选：改配置后即 12", pk["next_refresh_sec"] == 12)
            # TTL 联动：ttl = min(QUOTE_CACHE_TTL=3, refresh-2)；不同 pairs 换缓存键
            captured = {}
            orig_cache_get = WQ.cache.get

            def spy_get(key, ttl, producer, **kw):
                captured["ttl"] = ttl
                return orig_cache_get(key, ttl, producer, **kw)

            WQ.cache.get = spy_get
            try:
                C.save_system_config({"watch_refresh_sec": 3})
                WQ.get_watchlist_quotes([("SH", "600000")])
                check("TTL 联动：refresh=3 → ttl=1", captured.get("ttl") == 1,
                      str(captured))
                C.save_system_config({"watch_refresh_sec": 60})
                WQ.get_watchlist_quotes([("SH", "600004")])
                check("TTL 联动：refresh=60 → ttl=3（封顶）", captured.get("ttl") == 3)
            finally:
                WQ.cache.get = orig_cache_get
            WQ.SS.any_trading = lambda keys, now=None: False
            pk = WQ.get_watchlist_quotes([("SH", "600519")])
            check("自选：休市降频 30s", pk["next_refresh_sec"] == 30
                  and pk["trading"] is False)
        finally:
            WQ.SS.any_trading = orig_any
            WQ._fetch_raw = orig_raw

        # ==========================================================
        print("\nD. 新闻调度与保留（间隔门槛 / cleanup 天数 / 面板口径）")
        # ==========================================================
        from services import news as N

        C.save_system_config({"news_interval_sec": 600, "news_keep_days": 2})
        check("_interval 现读配置", N._interval() == 600)
        check("_keep_days 现读配置", N._keep_days() == 2)

        orig_dom, orig_frn = N._fetch_domestic, N._fetch_foreign
        calls = {"n": 0}

        def fake_dom():
            calls["n"] += 1
            return {"rows": [], "failed": []}

        N._fetch_domestic = fake_dom
        N._fetch_foreign = lambda: {"rows": [], "failed": []}
        try:
            N._LAST_COLLECT = 0.0
            N._LAST_REPORT = {}
            N.collect()                       # 首采
            n1 = calls["n"]
            rep = N.collect()                 # 刚采过 → fresh 跳过
            check("新鲜度门槛：interval 内跳过", rep.get("skipped") == "fresh"
                  and calls["n"] == n1)
            N._LAST_COLLECT = time.time() - 300   # 300s < 600s
            check("interval=600 时 300s 前的采集仍算新鲜",
                  N.collect().get("skipped") == "fresh")
            C.save_system_config({"news_interval_sec": 120})
            rep = N.collect()                 # 300s > 120s → 应真采
            check("interval 改 120 后立即触发真采（调度即时生效）",
                  "skipped" not in rep and calls["n"] == n1 + 1)
            N._LAST_COLLECT = time.time()
            check("force=True 绕过门槛", "skipped" not in N.collect(force=True))
        finally:
            N._fetch_domestic, N._fetch_foreign = orig_dom, orig_frn
            N._LAST_COLLECT = 0.0
            N._LAST_REPORT = {}

        # cleanup 天数走真库：造 3 天前 / 1 天前两条 bar_ 新闻
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM news_items WHERE run_id LIKE %s", ("bar_syscfg_%",))
            for rid, days_ago in (("bar_syscfg_old", 3), ("bar_syscfg_new", 1)):
                D._exec(conn, """INSERT INTO news_items
                    (run_id, news_time, title, summary, url, source, region,
                     hash, title_hash, `rank`, fetched_at)
                    VALUES (%s, NOW(), %s, '', %s, 'test', 'domestic',
                            %s, %s, 1, NOW() - INTERVAL %s DAY)""",
                        (rid, f"syscfg {rid}", f"https://t/{rid}",
                         f"h_{rid}", f"th_{rid}", days_ago))
        C.save_system_config({"news_keep_days": 2})
        removed = D.cleanup_bar_news(N._keep_days())
        with D.get_conn() as conn:
            left = D._rows(D._exec(conn,
                "SELECT run_id FROM news_items WHERE run_id LIKE %s", ("bar_syscfg_%",)))
        check("保留 2 天：3 天前被清、1 天前保留",
              removed >= 1 and [r["run_id"] for r in left] == ["bar_syscfg_new"],
              f"removed={removed} left={left}")
        C.save_system_config({"news_keep_days": 7})
        D.cleanup_bar_news(N._keep_days())
        with D.get_conn() as conn:
            left = D._rows(D._exec(conn,
                "SELECT run_id FROM news_items WHERE run_id LIKE %s", ("bar_syscfg_%",)))
        check("保留 7 天：1 天前不被误清", len(left) == 1)
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM news_items WHERE run_id LIKE %s", ("bar_syscfg_%",))

        # snapshot 只读库；refresh_async=False 避免抛后台采集线程
        C.save_system_config({"news_interval_sec": 900})
        snap = N.snapshot("cn", refresh_async=False)
        check("面板 refetch_seconds 取配置 900",
              snap.get("refetch_seconds") == 900, str(snap.get("refetch_seconds")))
        C.save_system_config({"news_interval_sec": 120})
        snap = N.snapshot("cn", refresh_async=False)
        check("面板间隔改 120 后即时反映", snap.get("refetch_seconds") == 120)

        # ==========================================================
        print("\nE. 回测保留修剪（只删终态 / CASCADE / worker 按配置）")
        # ==========================================================
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM bt_runs WHERE name LIKE %s", ("syscfg_prune_%",))

        def mk_run(tag, status, finished_min_ago=None):
            rid = D.create_bt_run({"name": f"syscfg_prune_{tag}", "type": "single",
                                   "strategy": "ma", "params": {"fast": 5, "slow": 20},
                                   "universe": {"code": "600519", "market": "SH"}})
            with D.get_conn() as conn:
                if status in ("succeeded", "failed"):
                    D._exec(conn, """UPDATE bt_runs SET status=%s,
                        finished_at=NOW() - INTERVAL %s MINUTE WHERE id=%s""",
                            (status, finished_min_ago or 0, rid))
                elif status == "running":
                    D._exec(conn, "UPDATE bt_runs SET status='running', started_at=NOW() WHERE id=%s", (rid,))
            return rid

        old1 = mk_run("old1", "succeeded", 120)
        old2 = mk_run("old2", "failed", 110)
        mid = mk_run("mid", "succeeded", 100)
        new = mk_run("new", "succeeded", 90)
        pend = mk_run("pend", "pending")
        runn = mk_run("runn", "running")

        n = D.prune_bt_runs(2)
        with D.get_conn() as conn:
            left_ids = {int(r["id"]) for r in D._rows(D._exec(conn,
                "SELECT id FROM bt_runs WHERE name LIKE %s", ("syscfg_prune_%",)))}
        check("keep=2：删 2 条最旧终态", n == 2, f"n={n}")
        check("pending/running 永不删", pend in left_ids and runn in left_ids)
        check("按 finished_at 倒序保留最新 2 条终态",
              mid in left_ids and new in left_ids
              and old1 not in left_ids and old2 not in left_ids, str(left_ids))
        check("keep 大于存量不删", D.prune_bt_runs(100) == 0)

        # CASCADE：给旧任务挂子表行，修剪后应一起消失
        victim = mk_run("cascade", "succeeded", 120)
        with D.get_conn() as conn:
            D._exec(conn, """INSERT INTO bt_metrics (run_id, total_return_pct)
                             VALUES (%s, 1.0)""", (victim,))
        D.prune_bt_runs(2)
        with D.get_conn() as conn:
            mrows = D._rows(D._exec(conn,
                "SELECT run_id FROM bt_metrics WHERE run_id=%s", (victim,)))
        check("子表随 CASCADE 清理", not mrows)

        # worker 按配置修剪（配置下限 10：此时剩 mid/new 2 条终态，
        # 再造 10 条更新的 → 共 12 条，keep=10 应删最旧的 mid/new）
        extras = [mk_run(f"x{i}", "succeeded", 80 - i * 5) for i in range(10)]
        C.save_system_config({"bt_keep_runs": 10})
        import worker as W
        src = Path(W.__file__).read_text(encoding="utf-8")
        check("worker 完成任务后按配置修剪",
              'prune_bt_runs(int(C.load_system_config()["bt_keep_runs"]))' in src)
        n = D.prune_bt_runs(int(C.load_system_config()["bt_keep_runs"]))
        with D.get_conn() as conn:
            fin_left = {int(r["id"]) for r in D._rows(D._exec(conn, """SELECT id FROM bt_runs
                WHERE name LIKE %s AND status IN ('succeeded','failed')""", ("syscfg_prune_%",)))}
        check("keep=10：12 条终态删最旧 2 条（mid/new）",
              n == 2 and len(fin_left) == 10
              and mid not in fin_left and new not in fin_left
              and set(extras) <= fin_left,
              f"n={n} left={len(fin_left)}")
        with D.get_conn() as conn:
            still = {int(r["id"]) for r in D._rows(D._exec(conn, """SELECT id FROM bt_runs
                WHERE name LIKE %s""", ("syscfg_prune_%",)))}
        check("修剪后 pending/running 仍在", pend in still and runn in still)
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM bt_runs WHERE name LIKE %s", ("syscfg_prune_%",))

        # ==========================================================
        print("\nF. 数据源开关（出口全覆盖 / 短路 / 零外网零熔断）")
        # ==========================================================
        from services.providers import base as B
        from services.providers import eastmoney as EM, tencent as TC, ths as TH, rss as RS

        # 18 个公开 fetch 出口全部挂 gate（漏一个 = 摘除不彻底）
        gated = []
        for mod, names in [
            (EM, ["fetch_popularity", "fetch_hk_by_amount", "fetch_hk_by_change",
                  "fetch_stock_list", "fetch_index_batch", "fetch_breadth",
                  "fetch_stock_detail", "fetch_week52", "fetch_fundamentals", "fetch_news"]),
            (TC, ["fetch_quotes_batch", "fetch_kline_ex", "fetch_kline",
                  "fetch_index_kline", "fetch_index_batch"]),
            (TH, ["fetch_hot"]),
            (RS, ["fetch_feed", "fetch_foreign_news"]),
        ]:
            for nm in names:
                fn = getattr(mod, nm)
                gated.append((f"{mod.__name__.split('.')[-1]}.{nm}",
                              getattr(fn, "__wrapped__", None) is not None))
        check("18 个 provider 出口全挂 source_gate",
              len(gated) == 18 and all(ok for _, ok in gated),
              str([n for n, ok in gated if not ok]))

        # 摘除全部四源 + 把 http 全部炸掉：任何真实外网尝试都会抛
        C.save_system_config({"sources_enabled": {
            "eastmoney": False, "tencent": False, "ths": False, "rss": False}})
        breaker_before = copy.deepcopy(B.breaker.status())
        orig_get, orig_post = B.http.get, B.http.post_json

        def boom(*a, **kw):
            raise AssertionError("摘除后仍发起外网请求！")

        B.http.get = B.http.post_json = boom
        try:
            results = {
                "EM.fetch_popularity": EM.fetch_popularity(),
                "EM.fetch_hk_by_amount": EM.fetch_hk_by_amount(),
                "EM.fetch_hk_by_change": EM.fetch_hk_by_change(),
                "EM.fetch_stock_list": EM.fetch_stock_list(),
                "EM.fetch_index_batch": EM.fetch_index_batch({"上证指数": "1.000001"}),
                "EM.fetch_breadth": EM.fetch_breadth({}),
                "EM.fetch_stock_detail": EM.fetch_stock_detail("SH", "600519"),
                "EM.fetch_week52": EM.fetch_week52("SH", "600519"),
                "EM.fetch_fundamentals": EM.fetch_fundamentals("SH", "600519"),
                "EM.fetch_news": EM.fetch_news(),
                "TC.fetch_quotes_batch": TC.fetch_quotes_batch([("SH", "600519")]),
                "TC.fetch_kline_ex": TC.fetch_kline_ex("SH", "600519"),
                "TC.fetch_kline": TC.fetch_kline("SH", "600519"),
                "TC.fetch_index_kline": TC.fetch_index_kline(),
                "TC.fetch_index_batch": TC.fetch_index_batch({"上证指数": "sh000001"}),
                "TH.fetch_hot": TH.fetch_hot(),
                "RS.fetch_feed": RS.fetch_feed("x", "https://example.com/rss"),
            }
            for nm, val in results.items():
                check(f"{nm} 短路返回空值", val == [] or val == {}, repr(val)[:80])
            frn = RS.fetch_foreign_news()
            check("RSS 聚合短路：items 空 + 如实标『已手动摘除』",
                  frn.get("items") == [] and frn.get("total_fetched") == 0
                  and any("手动摘除" in s for s in frn.get("failed_sources", [])),
                  str(frn)[:120])
            check("摘除零熔断计数（摘除≠故障）",
                  B.breaker.status() == breaker_before,
                  f"{breaker_before} -> {B.breaker.status()}")
        finally:
            B.http.get, B.http.post_json = orig_get, orig_post

        # 单源摘除只影响自己
        C.save_system_config({"sources_enabled": {
            "eastmoney": True, "tencent": True, "ths": False, "rss": True}})
        check("单源摘除：ths 关、其余开",
              C.source_enabled("ths") is False and C.source_enabled("eastmoney") is True
              and C.source_enabled("tencent") is True and C.source_enabled("rss") is True)
        check("摘除的 ths 出口短路", TH.fetch_hot() == [])

        # gate 每次现读配置：文件改回全开 → 立即恢复调用原函数
        write_full({"system": copy.deepcopy(C.DEFAULT_SYSTEM)})
        sentinel = {"called": False}
        probe = B.source_gate("eastmoney", [])(
            lambda: sentinel.update(called=True) or ["ok"])
        check("重新启用后 gate 放行原函数", probe() == ["ok"] and sentinel["called"])

        # 短路返回的空值必须是**独立副本**（2026-12-11 实测踩坑）
        # 原实现 `return empty` 直接把装饰器参数 `[]` 这个对象返回给调用方，
        # 而调用方普遍 `rows = fetch_xxx(); rows.append(...)` —— 一次 append 就把
        # 模块级的"空值"写成非空，后续所有调用拿到的都是被污染的那份。
        # 真实后果：摘除东财后 fetch_market_overview() 四个分组返回同一份累积列表，
        # 首页指数栏 19 张卡变 63 张。
        cfg_on = {"sources_enabled": {k: False for k in
                                      ("eastmoney", "ths", "tencent", "rss")}}
        C.save_system_config(cfg_on)
        check("四源确实已摘除（前置条件）",
              not C.source_enabled("eastmoney"), str(C.source_enabled("eastmoney")))
        gated_empty = B.source_gate("eastmoney", [])(
            lambda: ["不该被调用"])
        a1 = gated_empty()
        a1.append({"name": "污染"})
        a2 = gated_empty()
        check("短路返回值是独立副本（append 不污染下一次调用）",
              a2 == [], f"第二次拿到 {a2}")
        check("短路返回不共享同一对象", a1 is not a2)
        # 同名字的更危险：dict 空值被写入后，后续调用直接拿到脏字典
        gated_dict = B.source_gate("eastmoney", {})(lambda: {"x": 1})
        d1 = gated_dict()
        d1["polluted"] = True
        check("空 dict 同样不被污染", gated_dict() == {}, str(gated_dict()))

    finally:
        # 恢复 app_config.json 原状（含真实 llm 配置），清测试账号
        if backup is not None:
            C.APP_CONFIG_PATH.write_bytes(backup)
        elif C.APP_CONFIG_PATH.exists():
            C.APP_CONFIG_PATH.unlink()
        try:
            with D.get_conn() as conn:
                # 只删本轮造的临时账号（真实账号一个都不碰）
                D._exec(conn, "DELETE FROM users WHERE username=%s", (_PROBE,))
        except Exception:
            pass

    print(f"\n通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项：")
        for n in FAIL:
            print("  - " + n)
        return 1
    print("系统配置（PRD §9.2）验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
