"""认证 API：登录 / 登出 / 会话信息"""
from __future__ import annotations

import hmac
import secrets
import time

from flask import Blueprint, jsonify, request, session

import config as C
from app.security import (
    authed, client_ip, is_locked, record_fail, record_ok, verify_password,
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

    if not (hmac.compare_digest(username, C.ADMIN_USER) and verify_password(password)):
        record_fail(ip)
        return jsonify({"error": "invalid", "message": "账号或密码错误"}), 401

    record_ok(ip)
    session.clear()
    session.permanent = True
    session["sf_authed"] = True
    session["sf_user"] = username
    session["sf_exp"] = time.time() + C.SESSION_LIFETIME_HOURS * 3600
    session["csrf"] = secrets.token_hex(16)
    return jsonify({"ok": True, "username": username, "csrf_token": session["csrf"]})


@bp.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@bp.route("/api/me")
def api_me():
    if not authed():
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"username": session.get("sf_user"), "csrf_token": session.get("csrf")})
