"""报告池 API：期号报告 JSON + 原始 HTML"""
from __future__ import annotations

import json

from flask import Blueprint, abort, jsonify

import db as D
from app.security import login_required

bp = Blueprint("reports", __name__)


def _safe_json(s):
    if not s:
        return []
    try:
        v = json.loads(s)
        return v if isinstance(v, (list, dict)) else []
    except (ValueError, TypeError):
        return []


@bp.route("/api/report/<run_id>")
@login_required
def api_report(run_id: str):
    if not run_id.replace("_", "").isdigit():
        return jsonify({"error": "bad_request", "message": "无效期号"}), 400
    run = D.get_run(run_id)
    if not run:
        return jsonify({"error": "not_found", "message": "期号不存在"}), 404
    return jsonify({
        "run": run,
        "stocks": D.get_run_predictions(run_id),
        "market_factors": _safe_json(run.get("market_factors")),
        "market_risks": _safe_json(run.get("market_risks")),
    })


@bp.route("/api/report/<run_id>/html")
@login_required
def api_report_html(run_id: str):
    if not run_id.replace("_", "").isdigit():
        abort(404)
    html = D.get_report_html(run_id)
    if not html:
        abort(404)
    return html, 200, {"Content-Type": "text/html; charset=utf-8"}
