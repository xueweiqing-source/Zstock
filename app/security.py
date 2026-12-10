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

def _parse_trusted_proxies(spec: str) -> list:
    """解析 SF_TRUSTED_PROXIES（逗号分隔 IP/CIDR）为 ip_network 列表。

    非法条目跳过并告警（宁可少信任，不可把坏配置当全信任）。
    每次调用现解析：条目极少（个位数），开销可忽略，且测试/运维改环境变量即时生效。
    """
    import ipaddress
    import logging
    nets = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logging.getLogger("security").warning(
                "SF_TRUSTED_PROXIES 含非法条目 %r，已忽略", part)
    return nets


def _resolve_client_ip(remote_addr: str, fwd: str, trusted_spec: str) -> str:
    """纯函数：由 TCP 对端 + XFF 头 + 可信代理配置解析真实客户端 IP。

    规则（PRD §12.3 修复）：
    1. TCP 对端不在可信代理列表 → **完全无视 XFF**，直接用对端地址。
       这是默认行为（配置为空 = 谁都不信），伪造头无法绕过登录锁定。
    2. 对端可信 → 从 XFF **最右往左**剥掉可信代理跳，取第一个不可信地址。
       绝不取最左段——最左段是客户端自己写的，天然可伪造。
    3. 非法 IP 段（垃圾/注入串）直接丢弃，继续向左找合法不可信地址；
       整条链都不可解析时回退 TCP 对端。
    4. XFF 为空或全为可信代理 → 回退 TCP 对端（代理没带头，说明配置不完整，
       此时锁定按代理地址计，宁可误伤不可漏防）。
    5. 链首仍是可信代理（如边缘 nginx 用追加式 $proxy_add_x_forwarded_for，
       客户端把代理 IP 写进伪造链首）→ 同样回退 TCP 对端：真实客户端不可能
       是可信代理地址，出现即说明链被污染，保守处理。
    """
    import ipaddress
    remote = (remote_addr or "").strip()
    trusted = _parse_trusted_proxies(trusted_spec)

    def _is_trusted(ip_str: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        return any(addr in net for net in trusted)

    if not trusted or not remote or not _is_trusted(remote):
        return remote or "unknown"

    # 对端可信：从右往左剥可信跳。遇到非法段丢弃继续；
    # 剥完仍是可信地址（链首污染）或链空 → 回退对端。
    parts = [p.strip() for p in (fwd or "").split(",") if p.strip()]
    for part in reversed(parts):
        try:
            ipaddress.ip_address(part)
        except ValueError:
            continue  # 垃圾段丢弃，不作为客户端身份
        if not _is_trusted(part):
            return part
    return remote or "unknown"


def client_ip() -> str:
    """真实客户端 IP（登录限流的 key）。

    2.0 修复：旧实现无条件取 XFF 首段，攻击者每次请求换一个伪造 IP
    即可无限试口令（登录锁定形同虚设）。现在默认只认 TCP 对端，
    显式配置 SF_TRUSTED_PROXIES 后才解析 XFF，且从右往左剥可信跳。
    """
    return _resolve_client_ip(
        request.remote_addr or "",
        request.headers.get("X-Forwarded-For", ""),
        C.TRUSTED_PROXIES,
    )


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
