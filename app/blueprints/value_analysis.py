"""价值投资分析 API（凡人资本分析技能）

- GET  /api/value-analysis/meta             技能与 LLM 状态（前端展示「引擎来源」）
- GET  /api/value-analysis/reports          已完成的深度分析报告列表（随项目发布）
- GET  /api/value-analysis/reports/<id>     单份报告原始 HTML（前端 iframe 展示）
- POST /api/value-analysis/analyze          {market: a|hk|us, code}
        → 数据底稿 + Markdown 报告；LLM 未配置/失败时降级为确定性底稿
"""
from __future__ import annotations

import logging
import re

from flask import Blueprint, Response, jsonify, request

import config as C
import llm
from app.security import csrf_required, login_required
from services import value_analysis as VA
from services import value_reports as VR

log = logging.getLogger("app.value_analysis")

bp = Blueprint("value_analysis", __name__)

_MARKET_ALIASES = {"a": "a", "sh": "a", "sz": "a", "bj": "a", "hk": "hk", "us": "us"}
_CODE_RE = re.compile(r"^[A-Za-z0-9.\-]{1,12}$")
_US_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_HK_RE = re.compile(r"^\d{3,5}$")
_A_RE = re.compile(r"^\d{6}$")


def _llm_meta() -> dict:
    cfg = C.load_llm_config() if hasattr(C, "load_llm_config") else {}
    return {
        "llm_enabled": llm.llm_enabled(),
        "llm_model": cfg.get("model") or None,
        "prompt_chars": len(VA.skill_prompt()),
        "markets": {
            "a": "完整（F10 十年财务 + 分红 + 主营构成 + 行情/K线）",
            "hk": "行情/K线（F10 财务接口不可直连，财务表如实标注缺口）",
            "us": "行情/K线（F10 财务接口不可直连，财务表如实标注缺口）",
        },
    }


@bp.route("/api/value-analysis/meta")
@login_required
def api_meta():
    return jsonify(_llm_meta())


@bp.route("/api/value-analysis/reports")
@login_required
def api_reports():
    return jsonify({"items": VR.list_reports()})


@bp.route("/api/value-analysis/reports/<report_id>")
@login_required
def api_report_html(report_id: str):
    html = VR.read_report(report_id)
    if html is None:
        return jsonify({"ok": False, "message": "报告不存在"}), 404
    return Response(html, content_type="text/html; charset=utf-8")


@bp.route("/api/value-analysis/analyze", methods=["POST"])
@login_required
@csrf_required
def api_analyze():
    body = request.get_json(silent=True) or {}
    raw_market = str(body.get("market") or "").strip().lower()
    market = _MARKET_ALIASES.get(raw_market)
    if not market:
        return jsonify({"ok": False, "message": "market 需为 a/hk/us"}), 400

    code = str(body.get("code") or "").strip().upper().replace(" ", "")
    if market == "a" and code[:2] in ("SH", "SZ", "BJ"):
        code = code[2:]
    if not _CODE_RE.match(code):
        return jsonify({"ok": False, "message": "股票代码格式不合法"}), 400
    ok_code = (_A_RE.match(code) if market == "a"
               else _HK_RE.match(code) if market == "hk"
               else _US_RE.match(code))
    if not ok_code:
        return jsonify({"ok": False,
                        "message": "A股需 6 位数字；港股需 3-5 位数字；美股需字母代码"}), 400

    try:
        result = VA.run_analysis(market, code)
    except Exception as e:  # noqa: BLE001
        log.exception("价值投资分析失败 %s %s", market, code)
        return jsonify({"ok": False, "message": f"分析失败：{type(e).__name__}: {e}"}), 502
    return jsonify(result)
