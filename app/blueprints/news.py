"""消息栏 API（PRD §5.2.4）

- `GET  /api/news?region=cn|intl&limit=10`  → 只读库，过期时后台刷新，永不阻塞
- `POST /api/news/refresh`                  → 同步拉一次（CSRF + 1 次/分钟限流）

设计要点：首页首屏要求三区块互不阻塞（PRD §1.4），因此读取路径不允许等待外网；
拉取动作要么由后台线程（GET 发现过期时）、要么由用户显式触发（POST）执行。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from services import news as N
from app.security import csrf_required, login_required

log = logging.getLogger("app.news")

bp = Blueprint("news", __name__)


@bp.route("/api/news")
@login_required
def api_news():
    region = (request.args.get("region") or "cn").strip().lower()
    limit = min(max(request.args.get("limit", N.TOP_N, type=int), 1), 50)
    try:
        return jsonify(N.snapshot(region, limit=limit))
    except ValueError as e:
        return jsonify({"error": "bad_request", "message": str(e)}), 400
    except Exception as e:  # noqa: BLE001
        log.warning("消息栏获取失败: %s", e)
        return jsonify({"error": "fetch_failed", "message": f"获取消息失败: {e}"}), 500


@bp.route("/api/news/refresh", methods=["POST"])
@login_required
@csrf_required
def api_news_refresh():
    try:
        result = N.manual_refresh()
        return jsonify(result), (429 if result.get("throttled") else 200)
    except Exception as e:  # noqa: BLE001
        log.warning("消息栏手动刷新失败: %s", e)
        return jsonify({"ok": False, "message": f"刷新失败: {e}"}), 500
