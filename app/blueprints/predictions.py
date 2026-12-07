"""预测池 API：期号列表

2.0 改造点（PRD §5.3）：预测栏要分页 + K 线抽屉，届时在此扩展分页参数。
"""
from __future__ import annotations

from flask import Blueprint, jsonify

import db as D
from app.security import login_required

bp = Blueprint("predictions", __name__)


@bp.route("/api/runs")
@login_required
def api_runs():
    D.init_db()
    return jsonify({"runs": D.list_runs(50)})
