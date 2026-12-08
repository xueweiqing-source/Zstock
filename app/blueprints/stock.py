"""个股 API：详情 + K 线（含技术指标序列）

2.0 改造点（PRD §5.3 / §6）：K 线要支持日/周/月 + 前/后/不复权切换，
届时在 api_stock_klines 扩展 period 与 fq 参数。
"""
from __future__ import annotations

from typing import List

from flask import Blueprint, jsonify, request

import db as D
import indicators as ind
from services import providers as S
from app.security import login_required

bp = Blueprint("stock", __name__)

_VALID_MARKETS = ("SH", "SZ", "BJ", "HK")


@bp.route("/api/stock/<market>/<code>")
@login_required
def api_stock(market: str, code: str):
    if market not in _VALID_MARKETS or not code.isalnum() or len(code) > 8:
        return jsonify({"error": "bad_request"}), 400
    D.init_db()
    history = D.get_stock_history(code, market, 12)
    if not history:
        return jsonify({"error": "not_found", "message": "无该标的记录"}), 404
    return jsonify({
        "code": code, "market": market,
        "name": history[0].get("name") or "",
        "latest": history[0],
        "history": history,
        "pool": D.get_stock_pool_info(history[0]["run_id"], code, market),
    })


@bp.route("/api/stock/<market>/<code>/klines")
@login_required
def api_stock_klines(market: str, code: str):
    """K 线数据（画图用）

    口径优先级：qfq 前复权（实时）→ hfq 后复权（klines 表兜底）。
    返回 fq 字段标注口径，前端展示用。
    """
    if market not in _VALID_MARKETS or not code.isalnum() or len(code) > 8:
        return jsonify({"error": "bad_request"}), 400
    days = min(max(request.args.get("days", 120, type=int), 10), 500)

    rows: List[dict] = []
    # 北交所腾讯只有不复权数据，不能把返回标成 qfq（口径必须诚实）
    fq_used = "qfq" if S.kline_fq_supported(market) else ""

    # 1. 优先实时抓取 qfq（前复权，历史价与现价可比）
    try:
        rows = S.fetch_kline(market, code, days=days, fq=fq_used or "qfq")
    except Exception:
        rows = []

    # 2. 实时失败或数据太少 → klines 表（hfq 后复权，回补/每日落库）
    if len(rows) < 10:
        try:
            db_rows = D.get_klines(code, market, limit=days)
            if db_rows:
                rows = db_rows
                # 以库里记录的口径为准（北交所回补落的是不复权）
                fq_used = db_rows[0].get("fq_type") or fq_used
        except Exception:
            pass

    out = []
    for r in rows:
        out.append({
            "date": r.get("date", ""),
            "open": r.get("open"),
            "close": r.get("close"),
            "low": r.get("low"),
            "high": r.get("high"),
            "volume": r.get("volume"),
        })

    # 指标序列（可选）：与 rows 逐行对齐，口径同分析层（Cutler RSI / RSV→SMA KDJ）
    if out and request.args.get("indicators", "0") in ("1", "true", "yes"):
        ser = ind.compute_series(rows)
        for i, o in enumerate(out):
            o["rsi14"] = ser["rsi14"][i]
            o["macd_dif"] = ser["dif"][i]
            o["macd_dea"] = ser["dea"][i]
            o["macd_hist"] = ser["hist"][i]
            o["kdj_k"] = ser["k"][i]
            o["kdj_d"] = ser["d"][i]
            o["kdj_j"] = ser["j"][i]

    fq_label = {"qfq": "前复权", "hfq": "后复权", "": "不复权"}.get(fq_used, fq_used)
    return jsonify({"code": code, "market": market, "fq": fq_used,
                    "fq_label": fq_label, "days": days,
                    "indicators": bool(out and "rsi14" in out[0]), "rows": out})
