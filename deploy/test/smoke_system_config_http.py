#!/usr/bin/env python3
"""M4 系统配置真实 HTTP 联调（生产 web 进程 + 生产库）

与 verify_system_config.py（test client + 测试库）互补：这里打真实端口，
验证「Web 保存 → 运行中的服务立即按新配置下发」这条链路端到端成立。

安全约束：
- 只改 app_config.json 的 system 节，结束恢复原值（finally 保证）
- 不删任何业务数据；源开关只短暂摘除 ths/rss 并立即恢复

用法：
    docker compose exec -T web python deploy/test/smoke_system_config_http.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, "/app")

import requests  # noqa: E402

import config as C  # noqa: E402

BASE = os.environ.get("SF_SMOKE_BASE", "http://127.0.0.1:8501").rstrip("/")
S = requests.Session()
S.trust_env = False          # 本机代理会吞回环请求
PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  OK " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def call(method, path, body=None, csrf=None):
    h = {"X-CSRF-Token": csrf} if csrf else {}
    r = S.request(method, BASE + path, json=body, headers=h, timeout=30)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, {}


def main() -> int:
    orig = C.load_system_config()
    csrf = None
    # 自建临时账号：生产 admin 口令可能已在页面内改过（库是唯一权威，
    # 环境变量不再匹配），不能靠 env 口令登录，更不该重置真实管理员口令。
    import db as D  # noqa: E402
    smoke_user, smoke_pw = "__smoke_syscfg__", "SmokeSysCfg_2026_pwd"

    def drop_smoke_user():
        try:
            with D.get_conn() as conn:
                D._exec(conn, "DELETE FROM users WHERE username=%s", (smoke_user,))
        except Exception as e:  # noqa: BLE001
            print(f"  [警告] 临时账号清理失败，请手工删除 {smoke_user}：{e}")

    drop_smoke_user()
    D.upsert_user(smoke_user, D._hash_password(smoke_pw),
                  note="§9.2 联调临时账号（脚本结束自动删除）", must_change=0)
    try:
        sc, d = call("POST", "/api/login",
                     {"username": smoke_user, "password": smoke_pw})
        csrf = d.get("csrf_token")
        check("生产登录（临时账号）", sc == 200 and bool(csrf), str(sc))
        if not csrf:
            return 1

        sc, d = call("GET", "/api/settings/system")
        check("GET system 契约（system/defaults/limits/只读调度）",
              sc == 200 and d.get("system") == orig
              and len(d.get("schedules", [])) == 3, str(sc))

        # 1) 自选刷新间隔：改 17 → 三个端点立即下发 17（无需重启）
        sc, d = call("POST", "/api/settings/system", {"watch_refresh_sec": 17}, csrf)
        check("保存 watch_refresh_sec=17",
              sc == 200 and d["system"]["watch_refresh_sec"] == 17, str(sc))
        # 休市时后端固定降频 30（services/watchlist_quotes: refresh if trading else 30），
        # 这是正确行为；断言必须按 trading 分支，否则只在交易时段才通得过。
        for path in ("/api/watchlist", "/api/watchlist/quotes"):
            sc, d = call("GET", path)
            want = 17 if d.get("trading") else 30
            check(path + f" next_refresh_sec={want}（运行中即时生效/休市降频）",
                  sc == 200 and d.get("next_refresh_sec") == want,
                  str(sc) + " " + str(d.get("next_refresh_sec"))
                  + " trading=" + str(d.get("trading")))
        sc, d = call("GET", "/api/watchlist")
        groups = d.get("groups") or []
        if groups:
            gid = groups[0].get("id")
            sc, d = call("GET", "/api/groups/" + str(gid) + "/stocks")
            want = 17 if d.get("trading") else 30
            check(f"分组端点 next_refresh_sec={want}",
                  sc == 200 and d.get("next_refresh_sec") == want,
                  str(sc) + " " + str(d.get("next_refresh_sec")))

        # 2) 指数间隔：改 23 → /api/market/indices 下发（全休市=0 也是正确语义）
        sc, d = call("POST", "/api/settings/system", {"index_refresh_sec": 23}, csrf)
        check("保存 index_refresh_sec=23", sc == 200, str(sc))
        sc, d = call("GET", "/api/market/indices")
        ri, at = d.get("refresh_interval"), d.get("any_trading")
        check("指数 refresh_interval 按配置/休市语义",
              sc == 200 and ri == (23 if at else 0),
              "ri=" + str(ri) + " any_trading=" + str(at))

        # 3) 新闻间隔：改 777 → 面板 refetch_seconds=777（调度线程同口径现读）
        sc, d = call("POST", "/api/settings/system", {"news_interval_sec": 777}, csrf)
        check("保存 news_interval_sec=777", sc == 200, str(sc))
        sc, d = call("GET", "/api/news?region=cn")
        check("新闻面板 refetch_seconds=777",
              sc == 200 and d.get("refetch_seconds") == 777,
              str(sc) + " " + str(d.get("refetch_seconds")))

        # 4) 源开关真实短路：摘除 ths+rss → 热股池仍出数据（东财互备）+ 如实标注；
        #    国外新闻栏 items 空且 failed_sources 标「已手动摘除」
        sc, d = call("POST", "/api/settings/system",
                     {"sources_enabled": {"ths": False, "rss": False}}, csrf)
        check("摘除 ths+rss", sc == 200
              and d["system"]["sources_enabled"]["ths"] is False
              and d["system"]["sources_enabled"]["rss"] is False, str(sc))
        from services.providers import pool as P  # noqa: E402
        res = P.build_stock_pool()
        check("摘除后热股池仍有 A 股数据（东财降级链）",
              len(res.get("pool_a") or []) > 0, str(res.get("counts")))
        check("池 notes 如实标注同花顺缺席",
              any("同花顺" in n for n in res.get("notes") or []),
              str(res.get("notes")))
        sc, d = call("GET", "/api/news?region=foreign")
        # 面板读库（历史条目还在），短路验证走 provider 出口本身
        from services.providers import rss as RS  # noqa: E402
        frn = RS.fetch_foreign_news()
        check("国外 RSS 出口短路：items 空 + 标『已手动摘除』",
              frn.get("items") == []
              and any("手动摘除" in s for s in frn.get("failed_sources", [])),
              str(frn)[:120])
        sc, d = call("POST", "/api/settings/system",
                     {"sources_enabled": {"ths": True, "rss": True}}, csrf)
        check("恢复 ths+rss", sc == 200
              and d["system"]["sources_enabled"]["ths"] is True, str(sc))

        # 5) 422 真实拒绝（生产同样校验）
        sc, d = call("POST", "/api/settings/system", {"index_refresh_sec": 1}, csrf)
        check("越界保存 → 422 + errors", sc == 422 and bool(d.get("errors")), str(sc))
    finally:
        if csrf:
            sc, d = call("POST", "/api/settings/system", orig, csrf)
            print("恢复原配置:", sc,
                  "watch=", d.get("system", {}).get("watch_refresh_sec"),
                  "index=", d.get("system", {}).get("index_refresh_sec"),
                  "news=", d.get("system", {}).get("news_interval_sec"))
        drop_smoke_user()

    print()
    print("通过 " + str(len(PASS)) + " / " + str(len(PASS) + len(FAIL)))
    if FAIL:
        for n in FAIL:
            print("  - " + n)
        return 1
    print("系统配置真实 HTTP 联调全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
