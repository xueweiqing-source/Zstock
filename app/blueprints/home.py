"""首页 API：仪表盘聚合数据 + 指数栏 + 市场交易时段状态

2.0 改造点（PRD §5）：
- 指数栏已接入 provider 抽象（TTL 缓存 + singleflight + 东财→腾讯降级）
- 市场交易时段状态机在 `services/session.py`，通过 `/api/market/sessions` 暴露
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

import config as C
import db as D
from services import providers as S
from services import session as SS
from app.security import login_required

log = logging.getLogger("app.home")

bp = Blueprint("home", __name__)


@bp.route("/api/dashboard")
@login_required
def api_dashboard():
    D.init_db()
    runs = D.list_runs(8)
    latest = runs[0] if runs else None
    dist, conf_dist = {}, {}
    if latest:
        for p in D.get_run_predictions(latest["run_id"]):
            d = p.get("direction") or "—"
            dist[d] = dist.get(d, 0) + 1
            c = p.get("confidence") or "—"
            conf_dist[c] = conf_dist.get(c, 0) + 1
    llm_cfg = C.load_llm_config()
    llm_on = bool(llm_cfg.get("enabled") and llm_cfg.get("api_base") and llm_cfg.get("api_key"))
    # 市场指数概览（A股/港股/全球），合并进 dashboard 一次拿全
    try:
        market = S.fetch_market_overview()
    except Exception:  # noqa: BLE001
        market = {}
    return jsonify({
        "latest": latest,
        "runs": runs,
        "distribution": dist,
        "confidence_dist": conf_dist,
        "backtest": D.backtest_summary(),
        "market": market,
        "engine": {
            "llm_enabled": llm_on,
            "model": llm_cfg.get("model") if llm_on else None,
            "label": f"LLM（{llm_cfg.get('model')}）+ 量化指标交叉验证" if llm_on
                     else "确定性规则（LLM 未启用）",
        },
    })


@bp.route("/api/indices")
@login_required
def api_indices():
    """仪表盘三分区市场概览：A股 / 港股 / 全球指数"""
    try:
        data = S.fetch_market_overview()
        return jsonify(data)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": "fetch_failed", "message": f"获取指数数据失败: {e}"}), 502


@bp.route("/api/market/sessions")
@login_required
def api_market_sessions():
    """各市场交易时段状态（PRD §5.1.3）

    前端据此决定：是否 5s 高频刷新、休市时降频、是否提示"节假日未校验"。
    markets 逗号分隔，支持区域键（a_shares/hk/us/asia/europe）与市场键（SH/HK/US/JP…）。
    """
    raw = (request.args.get("markets") or "A,HK,US").strip()
    keys = [k for k in (x.strip() for x in raw.split(",")) if k]
    try:
        return jsonify(SS.sessions_snapshot(keys))
    except Exception as e:  # noqa: BLE001
        log.warning("市场时段状态获取失败: %s", e)
        return jsonify({"error": "session_failed", "message": str(e)}), 500
