"""横切安全层：登录鉴权、CSRF、登录限流、安全响应头、URL 前缀中间件

拆自原 webapp.py 的模块级横切逻辑。所有 blueprint 通过
`from app.security import login_required, csrf_required` 复用。

口令来源（2.0 起）：
    **库内 `users` 表是唯一权威**，环境变量 `SF_ADMIN_PASSWORD` 只在首次建库时
    用于播种（`db.ensure_admin_user`）。之前口令只在环境变量里，改密码要动
    `.env` + 重启，而 web / worker / cron 各读一次，改一处漏一处就出现
    "密码到底哪个生效"的问题。

注意：`_login_guard` 是模块级状态，gunicorn 多 worker 时每个进程各一份
（与拆分前行为一致）。
"""
from __future__ import annotations

import hmac
import time
from functools import wraps
from typing import Optional, Tuple

from flask import jsonify, request, session

import config as C
import db as D

_login_guard: dict = {}

# 口令策略：单账号系统，重点是别用弱口令，不做复杂度表演。
PASSWORD_MIN_LEN = 8
_WEAK_PASSWORDS = {
    "password", "passw0rd", "12345678", "123456789", "1234567890",
    "admin123", "admin888", "qwertyui", "abc12345", "changeme", "change_me",
    "11111111", "88888888", "adminadmin", "root1234",
}


# ============================================================
# URL 前缀中间件
# ============================================================

class PrefixMiddleware:
    """把 SF_URL_PREFIX 注入 SCRIPT_NAME，使应用可挂载在子路径（如 /forecast）"""

    def __init__(self, wsgi_app, prefix: str):
        self.wsgi_app = wsgi_app
        self.prefix = prefix

    def __call__(self, environ, start_response):
        if self.prefix and not environ.get("SCRIPT_NAME"):
            environ["SCRIPT_NAME"] = self.prefix
        return self.wsgi_app(environ, start_response)


# ============================================================
# 登录限流
# ============================================================

def client_ip() -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.remote_addr or "unknown"


def is_locked(ip: str) -> bool:
    info = _login_guard.get(ip)
    return bool(info and info.get("locked_until", 0) > time.time())


def record_fail(ip: str) -> None:
    info = _login_guard.setdefault(ip, {"fails": 0, "locked_until": 0.0})
    info["fails"] += 1
    if info["fails"] >= C.LOGIN_MAX_ATTEMPTS:
        info["locked_until"] = time.time() + C.LOGIN_LOCK_SECONDS
        info["fails"] = 0


def record_ok(ip: str) -> None:
    _login_guard.pop(ip, None)


# ============================================================
# 认证与 CSRF
# ============================================================

def authed() -> bool:
    if not session.get("sf_authed"):
        return False
    exp = session.get("sf_exp", 0)
    if exp and time.time() > exp:
        session.clear()
        return False
    return True


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not authed():
            return jsonify({"error": "unauthorized", "message": "请先登录"}), 401
        return view(*args, **kwargs)
    return wrapped


def csrf_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
        if not session.get("csrf") or not hmac.compare_digest(session.get("csrf", ""), token):
            return jsonify({"error": "csrf", "message": "会话校验失败，请刷新页面"}), 403
        return view(*args, **kwargs)
    return wrapped


def verify_password(password: str) -> bool:
    """校验**当前登录账号**的口令（改密时用来确认旧口令）。"""
    user = _current_user_row()
    return bool(user) and D.check_password(user.get("password_hash") or "", password)


def _current_user_row() -> Optional[dict]:
    name = session.get("sf_user") or ""
    if not name:
        return None
    return D.get_user(name)


def verify_login(username: str, password: str) -> Tuple[bool, str]:
    """登录校验，返回 `(通过, 失败原因)`。

    失败原因刻意区分"账号/口令不对"与"账号已禁用"：
    对管理员来说这两件事的处置完全不同（一个是输错了，一个是被停了）。
    但**对外只回笼统的"账号或密码错误"**，不暴露账号是否存在（见 auth.py）。
    """
    if not username or not password:
        return False, "empty"
    user = D.get_user(username)
    if not user:
        # 库还没播种时（首启环境变量也没给）也走这里——没有账号就是登不进
        return False, "no_user"
    if not int(user.get("is_active") or 0):
        return False, "inactive"
    if not D.check_password(user.get("password_hash") or "", password):
        return False, "bad_password"
    try:
        D.touch_user_login(username)
    except Exception:  # noqa: BLE001  记录登录时间失败不该拦人
        pass
    return True, ""


def check_password_strength(password: str) -> str:
    """口令强度校验，返回错误说明（空串 = 合格）。"""
    p = password or ""
    if len(p) < PASSWORD_MIN_LEN:
        return f"口令至少 {PASSWORD_MIN_LEN} 位"
    if p.strip().lower() in _WEAK_PASSWORDS:
        return "该口令在常见弱口令列表里，换一个"
    if len(set(p)) < 4:
        return "口令字符太单一，至少用 4 种不同字符"
    return ""


def change_password(username: str, old_password: str, new_password: str) -> Tuple[bool, str]:
    """改密：先验旧口令，再查新口令强度，最后落库。"""
    user = D.get_user(username)
    if not user:
        return False, "账号不存在"
    if not D.check_password(user.get("password_hash") or "", old_password):
        return False, "原口令不正确"
    err = check_password_strength(new_password)
    if err:
        return False, err
    if D.check_password(user.get("password_hash") or "", new_password):
        return False, "新口令不能与原口令相同"
    if not D.set_user_password(username, new_password, must_change=0):
        return False, "写入失败，账号可能已被删除"
    return True, ""


# ============================================================
# 应用级注册
# ============================================================

def init_security(app, url_prefix: str) -> None:
    """注册安全响应头与 URL 前缀中间件"""

    @app.after_request
    def _security_headers(resp):
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        # 前端用本地 vendor（Vue/antd），无外链脚本
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self' data:;"
        )
        return resp

    if url_prefix:
        app.wsgi_app = PrefixMiddleware(app.wsgi_app, url_prefix)
        app.config["APPLICATION_ROOT"] = url_prefix
