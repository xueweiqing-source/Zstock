"""大师持仓 API

- GET /api/masters            四位投资者的摘要（导航/联动用）
- GET /api/masters/<key>      单页完整数据（items / summary / extra）
"""
from __future__ import annotations

from flask import Blueprint, jsonify

from app.security import login_required
from services import masters as M

bp = Blueprint("masters", __name__)


@bp.route("/api/masters")
@login_required
def api_list():
    return jsonify({"items": M.summary_list()})


@bp.route("/api/masters/<key>")
@login_required
def api_detail(key: str):
    data = M.load(key)
    if not data:
        return jsonify({"error": "not_found", "message": "暂无该投资者的数据"}), 404
    return jsonify(data)
