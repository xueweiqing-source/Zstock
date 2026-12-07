"""系统 API：健康检查 + SPA 静态兜底

注意：spa() 是 catch-all，必须最后注册（register_blueprints 里已把 system 放末位）。
"""
from __future__ import annotations

from datetime import datetime

from flask import Blueprint, abort, jsonify, send_from_directory

from app import ROOT

bp = Blueprint("system", __name__)


@bp.route("/healthz")
def healthz():
    return jsonify({"status": "ok", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})


@bp.route("/", defaults={"path": ""})
@bp.route("/<path:path>")
def spa(path: str):
    if path.startswith("api/") or path.startswith("static/"):
        abort(404)
    return send_from_directory(str(ROOT / "static"), "index.html")
