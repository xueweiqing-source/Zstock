"""预测栏 API（PRD §5.3）

`GET /api/predictions?run_id=&market=&direction=&confidence=&only_gap=&sort=&order=&page=&page_size=`

- 服务端分页（默认 20/页，上限 100）+ 筛选 + 排序，全部在 SQL 层完成
- 联 `quotes_snap` 取现价/涨跌幅/PE/PB，涨红跌绿交给前端
- 顶部概览（方向分布/置信度分布/样本数/缺口数）按**全期**口径统计，不随分页变化
- `run_id` 缺省取最新一期；期号列表沿用 `GET /api/runs`
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

import db as D
from app.security import login_required

log = logging.getLogger("app.predictions")

bp = Blueprint("predictions", __name__)

_RUN_FIELDS = ("run_id", "generated_at", "weekday", "market_trend", "market_score",
               "news_count", "stock_count", "is_trading_day", "skipped_reason",
               "sentiment_score", "sentiment_label",
               # §9.1 引擎来源标注：历史期为 NULL，前端须显示「未记录」而非猜 rule
               "engine", "llm_used", "engine_note")


@bp.route("/api/runs")
@login_required
def api_runs():
    """报告池列表（PRD §7）。

    带按期命中率：未对账的期 hit_rate=None（前端显示「未对账」），
    **不返回 0** —— 没结算不等于全错。
    """
    D.init_db()
    try:
        limit = int(request.args.get("limit", "50"))
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 200))
    return jsonify({
        "runs": D.list_runs_with_hits(limit),
        "hit_note": "命中率 = 已对账预测中方向命中的占比，分母是已对账数（非预测总数）。"
                    "t+1 尚未到达或目标日无行情时为「未对账」，不计 0%。",
    })


@bp.route("/api/predictions")
@login_required
def api_predictions():
    D.init_db()
    run_id = (request.args.get("run_id") or "").strip()
    if not run_id:
        runs = D.list_runs(1)
        if not runs:
            return jsonify({"error": "no_runs",
                            "message": "还没有任何期号，先跑一期 pipeline"}), 404
        run_id = runs[0]["run_id"]

    run = D.get_run(run_id)
    if not run:
        return jsonify({"error": "not_found", "message": f"期号不存在: {run_id}"}), 404

    try:
        page = D.query_predictions(
            run_id,
            market=request.args.get("market", ""),
            direction=request.args.get("direction", ""),
            confidence=request.args.get("confidence", ""),
            only_gap=request.args.get("only_gap", "0") in ("1", "true", "yes"),
            sort=request.args.get("sort", "composite_score"),
            order=request.args.get("order", "desc"),
            page=request.args.get("page", 1, type=int) or 1,
            page_size=request.args.get("page_size", 20, type=int) or 20,
        )
    except ValueError as e:
        return jsonify({"error": "bad_request", "message": str(e)}), 400
    except Exception as e:  # noqa: BLE001
        log.warning("预测分页查询失败: %s", e)
        return jsonify({"error": "query_failed", "message": str(e)}), 500

    summary = D.predictions_summary(run_id)
    return jsonify({
        "run_id": run_id,
        "run": {k: run.get(k) for k in _RUN_FIELDS},
        "summary": summary,
        **page,
    })
