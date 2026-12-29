#!/usr/bin/env python3
"""目录拆分后的端到端回归：验证路由、鉴权、CSRF、SPA 兜底、URL 前缀与拆分前一致。

用 Flask test client，不需要真起端口。
用法：
    SF_ADMIN_PASSWORD=x SF_ADMIN_USER=admin python deploy/test/verify_app_split.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")
os.environ["SF_URL_PREFIX"] = ""          # 先测无前缀
# 2.0 仅支持 MySQL：必须提供 DB_HOST（不再有 SQLite 兜底）
if not os.environ.get("DB_HOST"):
    print("[错误] 2.0 已移除 SQLite 后端，本测试需要 MySQL。请设置 DB_HOST/DB_USER/DB_PASSWORD/DB_NAME。")
    sys.exit(2)

from app import create_app  # noqa: E402

app = create_app()
c = app.test_client()

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


print("=" * 70)
print("A. 路由清单（18 基础 + 首页 4 + 股票池 3 + 异步回测/任务 10 + 账号 2 + 指标管理 5 + 自选/分组 7 + 系统配置 2 = 51 条）")
print("=" * 70)
EXPECTED = {
    "/api/login", "/api/logout", "/api/me", "/api/dashboard", "/api/runs",
    "/api/report/<run_id>", "/api/report/<run_id>/html",
    "/api/stock/<market>/<code>", "/api/stock/<market>/<code>/klines",
    "/api/backtest", "/api/backtest/pool", "/api/backtest/stock/<market>/<code>",
    "/api/indices", "/api/market/sessions", "/api/settings", "/healthz", "/", "/<path:path>",
    # 2.0 M1 首页（PRD §5）：指数栏 / 消息栏 / 预测栏
    "/api/market/indices", "/api/news", "/api/news/refresh", "/api/predictions",
    # 2.0 M2 股票池底座（PRD §6.3.4）：全量主数据列表 / 覆盖统计 / 手动同步
    "/api/pool/stocks", "/api/pool/stats", "/api/pool/sync",
    # 2.0 M3 异步回测（PRD §8.2.5）+ 任务可观测性（PRD §9.4）
    "/api/backtest/runs", "/api/backtest/runs/<int:run_id>",
    "/api/backtest/runs/<int:run_id>/equity",
    "/api/backtest/runs/<int:run_id>/trades",
    "/api/backtest/runs/<int:run_id>/per-stock",
    "/api/backtest/compare", "/api/tasks", "/api/tasks/<name>/run",
    # 2.0 P1-1 回测对比组（列表/新建 同路径 + 单组 GET/PATCH/DELETE）
    "/api/backtest/compare-groups", "/api/backtest/compare-groups/<int:gid>",
    # 2.0 账号（口令落库）：当前账号信息 / 改密
    "/api/account", "/api/account/password",
    # 2.0 M3 指标管理（PRD §8.1）：两组参数 / 版本历史 / 保存 / 回滚 / 校验
    "/api/indicators", "/api/indicators/versions",
    "/api/indicators/versions/<int:version_id>",
    "/api/indicators/versions/<int:version_id>/activate",
    "/api/indicators/validate",
    # 2.0 M2 自选池 + 自定义分组（PRD §6.2 / §6.4，D8 多分组）：自选 4 + 分组 3
    "/api/watchlist", "/api/watchlist/quotes", "/api/watchlist/<int:watch_id>",
    "/api/watchlist/batch",
    "/api/groups", "/api/groups/<int:group_id>", "/api/groups/<int:group_id>/stocks",
    # 2.0 M4 系统配置（PRD §9.2）：GET/POST 同路径
    "/api/settings/system",
    # 2.0 M4 LLM 调用统计（PRD §9.1）：只读
    "/api/settings/llm/stats",
}
actual = {r.rule for r in app.url_map.iter_rules()} - {"/static/<path:filename>"}
missing = EXPECTED - actual
extra = actual - EXPECTED
check(f"路由总数 {len(actual)}/51", len(actual) == 51, f"实际 {len(actual)}")
check("无缺失路由", not missing, f"缺失 {missing}" if missing else "")
check("无多余路由", not extra, f"多余 {extra}" if extra else "")

print("\n" + "=" * 70)
print("B. 匿名访问：受保护接口必须 401")
print("=" * 70)
for path in ["/api/me", "/api/dashboard", "/api/runs", "/api/indices",
             "/api/backtest", "/api/settings"]:
    r = c.get(path)
    check(f"GET {path} → 401", r.status_code == 401, f"实际 {r.status_code}")

print("\n" + "=" * 70)
print("C. 健康检查与 SPA 兜底（无需登录）")
print("=" * 70)
r = c.get("/healthz")
check("GET /healthz → 200", r.status_code == 200, f"实际 {r.status_code}")
check("/healthz 返回 status=ok", (r.get_json() or {}).get("status") == "ok")

r = c.get("/")
check("GET / → SPA index.html", r.status_code == 200, f"实际 {r.status_code}")
r = c.get("/some/spa/route")
check("GET /some/spa/route → SPA", r.status_code == 200, f"实际 {r.status_code}")
r = c.get("/api/not-exist")
check("GET /api/not-exist → 404（不被 SPA 吞掉）", r.status_code == 404, f"实际 {r.status_code}")
r = c.get("/static/not-exist.js")
check("GET /static/not-exist.js → 404", r.status_code == 404, f"实际 {r.status_code}")

print("\n" + "=" * 70)
print("D. 登录流程 + 会话 + CSRF")
print("=" * 70)
# 账号以库为权威：其他验收脚本（account/xff/system_config）收尾会清 users，
# 且容器 SF_ADMIN_PASSWORD 是生产随机口令，与测试口令不同。
# 这里显式按测试口令播种（guard 已保证 DB_NAME 是测试库），消除执行顺序依赖。
from _guard import require_test_db  # noqa: E402
require_test_db("verify_app_split.py")
import db as D  # noqa: E402
with D.get_conn() as _conn:
    D._exec(_conn, "DELETE FROM users")
D.ensure_admin_user("admin", os.environ["SF_ADMIN_PASSWORD"])
D.set_user_password("admin", os.environ["SF_ADMIN_PASSWORD"], must_change=0)

r = c.post("/api/login", json={"username": "admin", "password": "wrong"})
check("错误口令 → 401", r.status_code == 401, f"实际 {r.status_code}")

r = c.post("/api/login", json={"username": "admin", "password": os.environ["SF_ADMIN_PASSWORD"]})
check("正确口令 → 200", r.status_code == 200, f"实际 {r.status_code}")
body = r.get_json() or {}
csrf = body.get("csrf_token")
check("返回 csrf_token", bool(csrf), f"csrf={csrf}")

r = c.get("/api/me")
check("登录后 GET /api/me → 200", r.status_code == 200, f"实际 {r.status_code}")
check("/api/me 返回用户名", (r.get_json() or {}).get("username") == "admin")

r = c.get("/api/runs")
check("登录后 GET /api/runs → 200", r.status_code == 200, f"实际 {r.status_code}")
check("/api/runs 返回 runs 数组", isinstance((r.get_json() or {}).get("runs"), list))

r = c.get("/api/settings")
check("登录后 GET /api/settings → 200", r.status_code == 200, f"实际 {r.status_code}")
sj = r.get_json() or {}
check("/api/settings 含 rules/llm/defaults",
      all(k in sj for k in ("rules", "llm", "defaults")))
check("/api/settings 对 api_key 脱敏", "api_key_set" in (sj.get("llm") or {}))
# 2026-12-29 规则与研判页签拆分：掩码串不再下发（前端回传真 key 会被覆盖），只留 api_key_set
check("/api/settings 不下发 api_key 掩码串", (sj.get("llm") or {}).get("api_key") == "")

print("\n" + "=" * 70)
print("E. CSRF 保护（写接口必须校验）")
print("=" * 70)
r = c.post("/api/settings", json={"action": "save", "rules": {}})
check("POST /api/settings 无 CSRF → 403", r.status_code == 403, f"实际 {r.status_code}")
r = c.post("/api/settings", json={"action": "save", "rules": {}},
           headers={"X-CSRF-Token": "bogus"})
check("POST /api/settings 错误 CSRF → 403", r.status_code == 403, f"实际 {r.status_code}")
r = c.post("/api/settings", json={"action": "reset_rules"},
           headers={"X-CSRF-Token": csrf})
check("POST /api/settings 正确 CSRF → 200", r.status_code == 200, f"实际 {r.status_code}")

print("\n" + "=" * 70)
print("F. 登出")
print("=" * 70)
r = c.post("/api/logout")
check("POST /api/logout → 200", r.status_code == 200, f"实际 {r.status_code}")
r = c.get("/api/me")
check("登出后 GET /api/me → 401", r.status_code == 401, f"实际 {r.status_code}")

print("\n" + "=" * 70)
print("G. 安全响应头")
print("=" * 70)
r = c.get("/healthz")
for h, v in [("X-Frame-Options", "SAMEORIGIN"),
             ("X-Content-Type-Options", "nosniff"),
             ("Referrer-Policy", "no-referrer"),
             ("Cache-Control", "no-store")]:
    check(f"{h}: {v}", r.headers.get(h) == v, f"实际 {r.headers.get(h)}")
check("含 CSP 头", "Content-Security-Policy" in r.headers)

print("\n" + "=" * 70)
print("H. URL 前缀中间件（SF_URL_PREFIX=/forecast）")
print("=" * 70)
os.environ["SF_URL_PREFIX"] = "/forecast"
import importlib
import app as app_pkg
importlib.reload(app_pkg)
import config as C
importlib.reload(C)
app2 = app_pkg.create_app()
c2 = app2.test_client()
r = c2.get("/healthz")
check("带前缀时 /healthz 仍 200（中间件注入 SCRIPT_NAME）", r.status_code == 200,
      f"实际 {r.status_code}")
check("APPLICATION_ROOT = /forecast",
      app2.config.get("APPLICATION_ROOT") == "/forecast",
      f"实际 {app2.config.get('APPLICATION_ROOT')}")
check("SESSION_COOKIE_PATH = /forecast/",
      app2.config.get("SESSION_COOKIE_PATH") == "/forecast/",
      f"实际 {app2.config.get('SESSION_COOKIE_PATH')}")

print("\n" + "=" * 70)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"   ✗ {f}")
    sys.exit(1)
print("全部通过：路由、鉴权、CSRF、SPA 兜底、安全头、URL 前缀均与拆分前一致。")
print("=" * 70)
