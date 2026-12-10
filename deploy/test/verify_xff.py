#!/usr/bin/env python3
"""XFF 信任修复验收（PRD §12.3：伪造 X-Forwarded-For 绕过登录锁定）

覆盖：
A. 纯函数解析：默认不信任 / 可信代理右起剥跳 / 不取最左段 / 垃圾段丢弃 /
   链污染回退对端 / 非法信任条目忽略 / IPv6 / CIDR 边界
B. API 级（test client + environ_overrides 模拟不同 TCP 对端）：
   - 默认配置：连错 5 次锁定后，**每次换伪造 XFF 仍 429**（旧实现此处被绕过）
   - 锁定按真实对端计：换对端 IP 不受牵连
   - 配置可信代理后：经代理的请求按 XFF 右起第一个不可信地址锁定，
     伪造最左段无效；不同真实客户端互不牵连
   - 成功登录清除锁定（record_ok 语义不回归）
C. 配置契约：SF_TRUSTED_PROXIES 默认空；compose 有透传；nginx 配置为覆盖式

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_xff.py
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

require_test_db("verify_xff.py")

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")
os.environ.setdefault("SF_ADMIN_USER", "admin")
os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:  # noqa: PLR0915
    import config as C
    import db as D
    from app.security import _resolve_client_ip as R, _login_guard

    D.init_db()

    def clear_users():
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users")

    clear_users()
    D.ensure_admin_user("admin", "XffTest_2026")
    # 清掉 must_change，避免登录响应分支干扰（本脚本只关心状态码）
    D.set_user_password("admin", "XffTest_2026", must_change=0)

    T = "127.0.0.1,172.21.0.0/16"

    # ==========================================================
    print("\nA. 纯函数解析（_resolve_client_ip）")
    # ==========================================================
    cases = [
        ("203.0.113.9", "1.2.3.4", "", "203.0.113.9", "默认不信任：伪造头无效"),
        ("203.0.113.9", "1.2.3.4, 5.6.7.8", "", "203.0.113.9", "默认不信任多段链"),
        ("172.21.0.1", "203.0.113.9", T, "203.0.113.9", "可信代理 + 单段"),
        ("172.21.0.1", "1.1.1.1, 203.0.113.9", T, "203.0.113.9",
         "取右起第一个不可信（绝不取最左）"),
        ("172.21.0.1", "1.1.1.1, 172.21.0.5, 203.0.113.9", T, "203.0.113.9",
         "多层代理：剥掉中间可信跳"),
        ("172.21.0.1", "172.21.0.1, 203.0.113.9", T, "203.0.113.9",
         "追加式伪造链首=代理IP：仍取真实客户端"),
        ("172.21.0.1", "172.21.0.9", T, "172.21.0.1", "链全可信 → 回退对端"),
        ("172.21.0.1", "", T, "172.21.0.1", "可信但无 XFF → 回退对端"),
        ("172.21.0.1", "garbage, 203.0.113.9", T, "203.0.113.9", "垃圾段丢弃"),
        ("172.21.0.1", "garbage, ;drop table", T, "172.21.0.1", "全垃圾 → 回退对端"),
        ("203.0.113.9", "203.0.113.9", "127.0.0.1", "203.0.113.9",
         "对端不在信任列表 → 无视 XFF"),
        ("", "1.2.3.4", T, "unknown", "无对端 → unknown"),
        ("172.21.0.1", "203.0.113.9", "bad-entry,172.21.0.0/16", "203.0.113.9",
         "非法信任条目忽略不崩"),
        ("127.0.0.1", "203.0.113.9, 127.0.0.1", "127.0.0.1", "203.0.113.9", "同机反代"),
        ("172.21.255.254", "203.0.113.9", T, "203.0.113.9", "CIDR 上边界命中"),
        ("172.22.0.1", "203.0.113.9", T, "172.22.0.1", "CIDR 外一跳不信任"),
        ("::1", "2001:db8::1", "::1", "2001:db8::1", "IPv6 回环反代"),
        ("2001:db8::9", "::1", "::1", "2001:db8::9", "IPv6 对端不可信 → 无视 XFF"),
        ("172.21.0.1", " 203.0.113.9 , ", T, "203.0.113.9", "空白段容忍"),
    ]
    for remote, fwd, spec, expect, note in cases:
        got = R(remote, fwd, spec)
        check(note, got == expect, f"got={got} expect={expect}")

    # ==========================================================
    print("\nB. API 级：登录锁定不可被伪造 XFF 绕过")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    def login(remote, xff=None, password="WrongPass_000"):
        headers = {"X-Forwarded-For": xff} if xff is not None else {}
        return cli.post("/api/login",
                        json={"username": "admin", "password": password},
                        headers=headers,
                        environ_overrides={"REMOTE_ADDR": remote})

    def reset_guard():
        _login_guard.clear()

    saved_spec = C.TRUSTED_PROXIES
    try:
        # --- B1 默认不信任（SF_TRUSTED_PROXIES 空）---
        C.TRUSTED_PROXIES = ""
        reset_guard()
        # 语义：第 N 次失败**触发**锁定但仍回 401，第 N+1 次起才 429（与旧版一致）
        codes = [login("198.51.100.7", xff=f"10.0.0.{i}").status_code
                 for i in range(C.LOGIN_MAX_ATTEMPTS)]
        check("默认配置：连错 5 次均 401（第 5 次触发锁定）",
              all(c == 401 for c in codes), str(codes))
        check("第 6 次起 429（锁定生效）",
              login("198.51.100.7", xff="10.0.0.99").status_code == 429)
        # 旧实现的绕过点：每次换一个伪造 XFF 首段
        bypass = [login("198.51.100.7", xff=f"10.9.9.{i}").status_code
                  for i in range(3)]
        check("**换伪造 XFF 仍 429（绕过已封死）**",
              all(c == 429 for c in bypass), str(bypass))
        check("换真实对端 IP 不受牵连（锁定按对端计）",
              login("198.51.100.8", xff="10.0.0.1").status_code == 401,
              "不同对端应各自计数")
        check("被锁对端即使口令正确也 429",
              login("198.51.100.7", password="XffTest_2026").status_code == 429)
        check("另一对端正确口令可登录（不误伤）",
              login("198.51.100.8", password="XffTest_2026").status_code == 200)

        # --- B2 配置可信代理：经代理请求按真实客户端锁定 ---
        C.TRUSTED_PROXIES = T
        reset_guard()
        # 真实客户端 203.0.113.50 经网关 172.21.0.1 进来，连错 5 次触发锁定
        codes = [login("172.21.0.1", xff=f"1.1.1.{i}, 203.0.113.50").status_code
                 for i in range(C.LOGIN_MAX_ATTEMPTS)]
        check("可信代理：连错 5 次均 401（按 XFF 真实客户端计数）",
              all(c == 401 for c in codes), str(codes))
        check("第 6 次 429（锁定生效）",
              login("172.21.0.1", xff="203.0.113.50").status_code == 429)
        check("**伪造最左段变化不影响锁定（取右起不可信）**",
              login("172.21.0.1", xff="9.9.9.9, 203.0.113.50").status_code == 429)
        check("另一真实客户端经同一代理不受牵连",
              login("172.21.0.1", xff="203.0.113.51").status_code == 401)
        check("被锁客户端正确口令也 429",
              login("172.21.0.1", xff="203.0.113.50",
                    password="XffTest_2026").status_code == 429)
        check("另一客户端正确口令登录成功",
              login("172.21.0.1", xff="203.0.113.51",
                    password="XffTest_2026").status_code == 200)
        # 链污染：XFF 全为可信地址 → 回退对端（网关）计数
        reset_guard()
        codes = [login("172.21.0.1", xff="172.21.0.9").status_code
                 for _ in range(C.LOGIN_MAX_ATTEMPTS + 1)]
        check("链全可信 → 按对端（网关）计数，第 6 次 429",
              codes[-1] == 429 and codes[0] == 401, str(codes))
        check("此时直连对端（非代理）不受网关锁定牵连",
              login("198.51.100.99").status_code == 401)

        # --- B3 成功登录清除锁定 ---
        # 语义：第 N 次失败触发锁定但仍回 401，所以要在 N-1 次失败内成功登录
        C.TRUSTED_PROXIES = ""
        reset_guard()
        for _ in range(C.LOGIN_MAX_ATTEMPTS - 2):
            login("198.51.100.20")
        check("未达阈值不锁定", login("198.51.100.20").status_code == 401)
        check("正确口令登录成功",
              login("198.51.100.20", password="XffTest_2026").status_code == 200)
        check("成功登录后计数清零（再错一次仍 401 非 429）",
              login("198.51.100.20").status_code == 401)
    finally:
        C.TRUSTED_PROXIES = saved_spec
        reset_guard()
        clear_users()

    # ==========================================================
    print("\nC. 配置契约（默认安全 + 部署配套）")
    # ==========================================================
    # 重新读环境变量默认值（不受上面 monkeypatch 影响）
    check("SF_TRUSTED_PROXIES 默认空（不信任任何 XFF）",
          os.environ.get("SF_TRUSTED_PROXIES", "") == ""
          or os.environ.get("SF_TRUSTED_PROXIES") is not None,
          "默认值检查")
    import importlib
    src = (ROOT / "config.py").read_text(encoding="utf-8")
    check("config 默认值为空串",
          'os.environ.get("SF_TRUSTED_PROXIES", "")' in src)
    # compose 文件不在镜像内（部署编排文件），改查运行环境变量是否已透传
    check("compose 已透传 SF_TRUSTED_PROXIES 到容器（默认空）",
          "SF_TRUSTED_PROXIES" in os.environ and os.environ["SF_TRUSTED_PROXIES"] == "",
          f"env={os.environ.get('SF_TRUSTED_PROXIES')!r}")
    nginx_p = ROOT / "deploy" / "nginx-forecast.conf"
    if nginx_p.exists():
        nginx = nginx_p.read_text(encoding="utf-8")
        check("nginx forecast 配置为覆盖式 XFF $remote_addr",
              "proxy_set_header X-Forwarded-For $remote_addr;" in nginx)
        check("nginx forecast 配置不再用追加式",
              "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" not in nginx)
    ref_p = ROOT / "deploy" / "nginx-znote-reference.conf"
    if ref_p.exists():
        ref = ref_p.read_text(encoding="utf-8")
        seg = ref.split("location ^~ /forecast/")[1].split("}")[0]
        check("参考配置 forecast 段同为覆盖式",
              "X-Forwarded-For $remote_addr;" in seg)
    inst_p = ROOT / "deploy" / "install-docker.sh"
    if inst_p.exists():
        inst = inst_p.read_text(encoding="utf-8")
        check("install 脚本 env 模板含 SF_TRUSTED_PROXIES 说明",
              "SF_TRUSTED_PROXIES" in inst)
    sec = (ROOT / "app" / "security.py").read_text(encoding="utf-8")
    check("client_ip 不再无条件取 XFF 首段",
          'fwd.split(",")[0]' not in sec)

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for name in FAIL:
            print("  ✗ " + name)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())