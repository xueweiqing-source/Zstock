"""认证 API：登录 / 登出 / 会话信息 / 改密

口令以 `users` 表为准（`db.ensure_admin_user` 首启用环境变量播种），
环境变量不是运行时权威——见 app/security.py 顶部说明。
"""
from __future__ import annotations

import secrets
import time

from flask import Blueprint, jsonify, request, session

import config as C
import db as D
from app.security import (
    authed, change_password, client_ip, csrf_required, is_locked, login_required,
    record_fail, record_ok, verify_login,
)

bp = Blueprint("auth", __name__)


@bp.route("/api/login", methods=["POST"])
def api_login():
    ip = client_ip()
    if is_locked(ip):
        return jsonify({"error": "locked", "message": "登录尝试过于频繁，请 15 分钟后再试"}), 429

    data = request.get_json(silent=True) or request.form
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    ok, reason = verify_login(username, password)
    if not ok:
        record_fail(ip)
        # 对外**不区分**账号不存在 / 口令错误，避免枚举账号；
        # 只有"账号被禁用"单独提示，否则管理员会以为是记错密码而反复重试
        if reason == "inactive":
            return jsonify({"error": "inactive", "message": "该账号已禁用，请联系管理员"}), 403
        if reason == "no_user":
            # 只有库内**一条账号都没有**时才解释原因（那是部署没播种，不是输错了）。
            # 库里有账号时一律回笼统消息——否则这个分支就成了账号枚举口子：
            # 拿任意用户名试一次，就能从提示文案判断它是否存在。
            if D.count_users() == 0:
                return jsonify({"error": "invalid",
                                "message": "账号或密码错误（库内尚未创建账号，"
                                           "请设置 SF_ADMIN_PASSWORD 后重启完成首次初始化）"}), 401
        return jsonify({"error": "invalid", "message": "账号或密码错误"}), 401

    record_ok(ip)
    user = D.get_user(username) or {}
    session.clear()
    session.permanent = True
    session["sf_authed"] = True
    session["sf_user"] = username
    session["sf_exp"] = time.time() + C.SESSION_LIFETIME_HOURS * 3600
    session["csrf"] = secrets.token_hex(16)
    return jsonify({
        "ok": True,
        "username": username,
        "csrf_token": session["csrf"],
        # 首次用环境变量播种的账号提示改密；改过之后为 False
        "must_change_password": bool(user.get("must_change")),
    })


@bp.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@bp.route("/api/me")
def api_me():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    user = D.get_user(session.get("sf_user") or "") or {}
    return jsonify({
        "username": session.get("sf_user"),
        "csrf_token": session.get("csrf"),
        "must_change_password": bool(user.get("must_change")),
        "last_login_at": user.get("last_login_at"),
    })


@bp.route("/api/account/password", methods=["POST"])
@login_required
@csrf_required
def api_change_password():
    """改密：验旧口令 + 强度校验，成功后**不踢掉当前会话**（否则用户刚改完就被登出）。"""
    body = request.get_json(silent=True) or {}
    old = body.get("old_password") or ""
    new = body.get("new_password") or ""

    username = session.get("sf_user") or ""
    ok, err = change_password(username, old, new)
    if not ok:
        return jsonify({"error": "bad_request", "message": err}), 400
    return jsonify({"ok": True, "message": "口令已更新"})


@bp.route("/api/account")
@login_required
def api_account():
    """当前账号信息（不含哈希）——设置页展示用。"""
    user = D.get_user(session.get("sf_user") or "") or {}
    return jsonify({
        "username": user.get("username"),
        "is_active": bool(user.get("is_active")),
        "must_change_password": bool(user.get("must_change")),
        "note": user.get("note"),
        "created_at": user.get("created_at"),
        "updated_at": user.get("updated_at"),
        "last_login_at": user.get("last_login_at"),
    })
