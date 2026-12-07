"""横切安全层：登录鉴权、CSRF、登录限流、安全响应头、URL 前缀中间件

拆自原 webapp.py 的模块级横切逻辑。所有 blueprint 通过
`from app.security import login_required, csrf_required` 复用。

注意：`_login_guard` 与 `_PASSWORD_HASH` 是模块级状态，
gunicorn 多 worker 时每个进程各一份（与拆分前行为一致）。
"""
from __future__ import annotations

import hmac
import time
from functools import wraps

from flask import jsonify, request, session
from werkzeug.security import generate_password_hash, check_password_hash

import config as C

_PASSWORD_HASH = generate_password_hash(C.ADMIN_PASSWORD, method="pbkdf2:sha256")
_login_guard: dict = {}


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
    return check_password_hash(_PASSWORD_HASH, password)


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
