#!/usr/bin/env python3
"""登录账号（users）验收脚本 —— 口令从环境变量改为数据库持久化

覆盖：
A. schema 契约：users 表字段 / 唯一键 / 不含明文列
B. 播种语义：库空时用环境变量建号（must_change=1）、库内已有账号时环境变量**不动库**、
   空口令 / 弱口令拒绝播种
C. DAO：get_user / upsert_user 覆盖语义 / set_user_password / set_user_active /
   touch_user_login / list_users 不含哈希
D. 口令哈希：不是明文、每次哈希不同（salt）、check_password 正误分支、
   空哈希不放行、坏哈希不放行
E. 登录：正确/错误口令、不存在账号、禁用账号、错误文案不泄露账号是否存在
F. 改密：验旧口令、强度校验（过短/弱口令/字符单一/与旧的相同）、成功后旧口令失效、
   新口令可登录、改密不踢当前会话
G. API：/api/account 字段、/api/account/password 需登录 + CSRF、
   must_change_password 从 1 变 0

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_account.py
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

require_test_db("verify_account.py")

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
    import db as D

    D.init_db()

    def clear_users():
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users")

    # ==========================================================
    print("\nA. schema 契约")
    # ==========================================================
    with D.get_conn() as conn:
        cols = {r["Field"]: r for r in D._rows(D._exec(conn, "SHOW COLUMNS FROM users"))}
        idx = D._rows(D._exec(conn, "SHOW INDEX FROM users"))
    need = {"id", "username", "password_hash", "is_active", "must_change",
            "note", "created_at", "updated_at", "last_login_at"}
    check("users 表字段齐全", need <= set(cols), f"缺 {sorted(need - set(cols))}")
    check("password_hash 足够长（pbkdf2 串约 100+ 字符）",
          "varchar" in cols["password_hash"]["Type"].lower()
          and int("".join(c for c in cols["password_hash"]["Type"] if c.isdigit()) or 0) >= 255,
          str(cols["password_hash"]["Type"]))
    check("username 有唯一键",
          any(i["Key_name"] == "uq_users_username" and i["Non_unique"] == 0 for i in idx),
          str([i["Key_name"] for i in idx]))
    check("表中不存在明文口令列",
          not any(k in cols for k in ("password", "pwd", "passwd", "plain")),
          str(sorted(cols)))

    # ==========================================================
    print("\nB. 播种语义（ensure_admin_user）")
    # ==========================================================
    clear_users()
    check("库空 + 弱口令 → weak", D.ensure_admin_user("admin", "123") == "weak")
    check("库空 + 空口令 → empty", D.ensure_admin_user("admin", "") == "empty")
    check("库空且拒绝播种后仍无账号", D.count_users() == 0)

    state = D.ensure_admin_user("admin", "SeedPass_2026")
    check("库空 + 合规口令 → created", state == "created", state)
    u = D.get_user("admin")
    check("播种后账号存在", bool(u))
    check("播种账号 is_active=1", int(u["is_active"]) == 1)
    check("播种账号 must_change=1（提示改密）", int(u["must_change"]) == 1, str(u["must_change"]))
    check("播种记录了 note", bool(u.get("note")), str(u.get("note")))
    check("播种后口令可用", D.check_password(u["password_hash"], "SeedPass_2026"))

    # 库内已有账号：环境变量不得覆盖
    state2 = D.ensure_admin_user("admin", "AnotherEnvPass_9")
    check("库内有账号 → exists", state2 == "exists", state2)
    u2 = D.get_user("admin")
    check("环境变量不覆盖库内口令（核心语义）",
          D.check_password(u2["password_hash"], "SeedPass_2026")
          and not D.check_password(u2["password_hash"], "AnotherEnvPass_9"))
    check("环境变量不改变 must_change", int(u2["must_change"]) == 1)

    # ==========================================================
    print("\nC. DAO 行为")
    # ==========================================================
    check("get_user 不存在返回 None", D.get_user("nobody") is None)
    check("get_user 空串返回 None", D.get_user("") is None)
    check("count_users 统计正确", D.count_users() == 1, str(D.count_users()))

    D.upsert_user("ops", "hash-placeholder-1", note="运维")
    check("upsert_user 可建第二账号", D.count_users() == 2)
    D.upsert_user("ops", "hash-placeholder-2")
    check("upsert_user 覆盖口令（不保留旧值）",
          (D.get_user("ops") or {}).get("password_hash") == "hash-placeholder-2")
    check("upsert_user 空 note 不清空原有 note",
          (D.get_user("ops") or {}).get("note") == "运维",
          str((D.get_user("ops") or {}).get("note")))

    n = D.set_user_password("ops", "RealOpsPass_888")
    check("set_user_password 返回受影响行数", n == 1, str(n))
    check("set_user_password 后口令可校验",
          D.check_password((D.get_user("ops") or {}).get("password_hash"), "RealOpsPass_888"))
    check("set_user_password 对不存在账号返回 0", D.set_user_password("ghost", "Whatever_123") == 0)

    check("set_user_active(False) 生效", D.set_user_active("ops", False) == 1
          and int((D.get_user("ops") or {}).get("is_active")) == 0)
    check("set_user_active(True) 生效", D.set_user_active("ops", True) == 1
          and int((D.get_user("ops") or {}).get("is_active")) == 1)

    D.touch_user_login("ops")
    check("touch_user_login 记录时间", bool((D.get_user("ops") or {}).get("last_login_at")),
          str((D.get_user("ops") or {}).get("last_login_at")))

    users = D.list_users()
    check("list_users 返回全部账号", len(users) == 2, str(len(users)))
    check("list_users 不含 password_hash",
          all("password_hash" not in x for x in users), str(list(users[0]))[:120])
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM users WHERE username='ops'")

    # ==========================================================
    print("\nD. 口令哈希")
    # ==========================================================
    h1 = D._hash_password("SamePass_123")
    h2 = D._hash_password("SamePass_123")
    check("哈希不是明文", "SamePass_123" not in h1, h1[:40])
    check("哈希带 pbkdf2 前缀", h1.startswith("pbkdf2:sha256"), h1[:30])
    check("同口令两次哈希不同（每账号独立 salt）", h1 != h2)
    check("两个哈希都能校验通过",
          D.check_password(h1, "SamePass_123") and D.check_password(h2, "SamePass_123"))
    check("错误口令不通过", not D.check_password(h1, "SamePass_124"))
    check("空哈希不放行", not D.check_password("", "SamePass_123"))
    check("坏哈希不放行（不抛异常）", not D.check_password("not-a-hash", "SamePass_123"))
    check("空口令不放行", not D.check_password(h1, ""))

    # ==========================================================
    print("\nE. 登录与改密（业务层）")
    # ==========================================================
    from app import security as S

    ok, why = S.verify_login("admin", "SeedPass_2026")
    check("正确口令登录通过", ok, why)
    ok, why = S.verify_login("admin", "WrongPass_999")
    check("错误口令被拒（bad_password）", (not ok) and why == "bad_password", why)
    ok, why = S.verify_login("nobody", "SeedPass_2026")
    check("不存在账号被拒（no_user）", (not ok) and why == "no_user", why)
    ok, why = S.verify_login("admin", "")
    check("空口令被拒（empty）", (not ok) and why == "empty", why)

    D.set_user_active("admin", False)
    ok, why = S.verify_login("admin", "SeedPass_2026")
    check("禁用账号被拒且有独立原因（inactive）", (not ok) and why == "inactive", why)
    D.set_user_active("admin", True)

    # 强度策略
    check("口令过短被拒", bool(S.check_password_strength("ab1")), "")
    check("常见弱口令被拒", bool(S.check_password_strength("password")), "")
    check("字符过于单一被拒", bool(S.check_password_strength("aaaaaaaaaaaa")), "")
    check("合规口令通过", S.check_password_strength("NewPass_2026") == "")

    ok, err = S.change_password("admin", "WrongOld_111", "NewPass_2026")
    check("改密需原口令正确", (not ok) and "原口令" in err, err)
    ok, err = S.change_password("admin", "SeedPass_2026", "short")
    check("改密校验新口令强度", (not ok) and "位" in err, err)
    ok, err = S.change_password("admin", "SeedPass_2026", "SeedPass_2026")
    check("改密拒绝与旧口令相同", (not ok) and "相同" in err, err)
    ok, err = S.change_password("admin", "SeedPass_2026", "NewPass_2026")
    check("合规改密成功", ok, err)
    check("改密后旧口令失效", not D.check_password((D.get_user("admin") or {}).get(
        "password_hash"), "SeedPass_2026"))
    check("改密后新口令可用", D.check_password((D.get_user("admin") or {}).get(
        "password_hash"), "NewPass_2026"))
    check("改密后 must_change 归零", int((D.get_user("admin") or {}).get("must_change")) == 0,
          str((D.get_user("admin") or {}).get("must_change")))

    # ==========================================================
    print("\nF. API（/api/login、/api/account、/api/account/password）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    r = cli.get("/api/account")
    check("匿名 /api/account 401", r.status_code == 401, str(r.status_code))
    r = cli.post("/api/account/password", json={})
    check("匿名改密 401", r.status_code == 401, str(r.status_code))

    r = cli.post("/api/login", json={"username": "admin", "password": "NewPass_2026"})
    body = r.get_json() or {}
    check("库内口令登录 200", r.status_code == 200, r.get_data(as_text=True)[:120])
    check("登录返回 must_change_password 字段", "must_change_password" in body, str(list(body)))
    csrf = body.get("csrf_token") or ""

    r = cli.post("/api/login", json={"username": "admin", "password": "BadPass_000"})
    txt = r.get_data(as_text=True)
    check("错误口令 401", r.status_code == 401)
    check("错误文案不含'不存在账号'类泄露", "尚未创建账号" not in txt, txt[:140])

    # 账号枚举：库内已有账号时，不存在的用户名不得给出不同文案
    r1 = cli.post("/api/login", json={"username": "nobody", "password": "x"})
    r2 = cli.post("/api/login", json={"username": "admin", "password": "x"})
    check("不存在的账号与错误口令返回同一文案",
          (r1.get_json() or {}).get("message") == (r2.get_json() or {}).get("message"),
          f'{r1.get_json()} vs {r2.get_json()}')

    r = cli.get("/api/account")
    body = r.get_json() or {}
    check("/api/account 200", r.status_code == 200, str(r.status_code))
    check("/api/account 不含哈希", "password_hash" not in body, str(list(body)))
    check("/api/account 含 must_change_password", "must_change_password" in body)
    check("/api/account 含 last_login_at", "last_login_at" in body)

    r = cli.post("/api/account/password", json={"old_password": "x", "new_password": "NewPass_2027"})
    check("改密无 CSRF 403", r.status_code == 403, str(r.status_code))

    H = {"X-CSRF-Token": csrf}
    r = cli.post("/api/account/password", headers=H,
                 json={"old_password": "WrongOld_1", "new_password": "NewPass_2027"})
    check("改密原口令错 400", r.status_code == 400, str(r.status_code))
    r = cli.post("/api/account/password", headers=H,
                 json={"old_password": "NewPass_2026", "new_password": "abc"})
    check("改密弱口令 400", r.status_code == 400, str(r.status_code))
    r = cli.post("/api/account/password", headers=H,
                 json={"old_password": "NewPass_2026", "new_password": "ApiPass_2027"})
    check("合规改密 200", r.status_code == 200, r.get_data(as_text=True)[:120])

    # 改密后当前会话仍在（不该被立刻踢掉）
    r = cli.get("/api/account")
    check("改密后当前会话仍有效", r.status_code == 200, str(r.status_code))

    r = cli.post("/api/login", json={"username": "admin", "password": "NewPass_2026"})
    check("改密后旧口令登录失败", r.status_code == 401, str(r.status_code))
    r = cli.post("/api/login", json={"username": "admin", "password": "ApiPass_2027"})
    check("改密后新口令登录成功", r.status_code == 200, str(r.status_code))

    # 收尾：清掉夹具，避免污染测试库
    clear_users()

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
