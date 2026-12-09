"""系统 API：健康检查 + SPA 静态兜底

注意：spa() 是 catch-all，必须最后注册（register_blueprints 里已把 system 放末位）。
"""
from __future__ import annotations

from flask import Blueprint, abort, jsonify, send_from_directory

import config as C
from app import ROOT

bp = Blueprint("system", __name__)


@bp.route("/healthz")
def healthz():
    # 时间统一走 C.now_bj()：容器默认时区是 UTC，用 datetime.now() 会少 8 小时，
    # 排查问题时最容易误判"跑批时间是错的"还是"服务是错的"。
    return jsonify({"status": "ok", "time": C.now_bj().strftime("%Y-%m-%d %H:%M:%S")})


@bp.route("/", defaults={"path": ""})
@bp.route("/<path:path>")
def spa(path: str):
    if path.startswith("api/") or path.startswith("static/"):
        abort(404)
    return send_from_directory(str(ROOT / "static"), "index.html")
