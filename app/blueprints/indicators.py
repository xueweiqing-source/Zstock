"""指标管理 API（PRD §8.1，M3 硬依赖）

两组参数：technical（技术指标）/ rule（43 项分析规则阈值）。
- GET  /api/indicators            → 两组元数据 + 当前生效版本 + 默认值
- GET  /api/indicators/versions   → 版本历史（?kind=technical|rule）
- GET  /api/indicators/versions/<id> → 单版本完整快照
- POST /api/indicators            → 校验并保存新版本（默认立即生效）
- POST /api/indicators/versions/<id>/activate → 回滚/激活指定版本
- POST /api/indicators/validate   → 只校验不保存（前端即时提示用）

版本不可变：保存=新增快照行；回滚=切换 is_active，不复制内容。
校验统一走 indicator_params.validate_params，与 pipeline/worker 同一套规则。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, session

import db as D
import indicator_params as IP
from app.security import csrf_required, login_required

log = logging.getLogger("app.indicators")

bp = Blueprint("indicators", __name__)


def _bad(msg: str, code: int = 400):
    return jsonify({"error": "bad_request", "message": msg}), code


def _version_brief(row: dict) -> dict:
    """版本列表用的轻量视图（不带完整 params，避免 43 项 × N 版本撑爆响应）。"""
    return {k: row.get(k) for k in
            ("id", "kind", "version", "is_active", "note", "created_by", "created_at")}


@bp.route("/api/indicators")
@login_required
def api_indicators():
    D.init_db()
    out = {"kinds": {}}
    for kind in IP.KINDS:
        active = D.get_active_indicator(kind)
        params = IP.merge_active(kind, (active or {}).get("params"))
        out["kinds"][kind] = {
            "meta": IP.meta(kind),
            "defaults": IP.defaults(kind),
            "params": params,
            "active": _version_brief(active) if active else None,
        }
    return jsonify(out)


@bp.route("/api/indicators/versions")
@login_required
def api_indicator_versions():
    kind = (request.args.get("kind") or "").strip()
    if kind and kind not in IP.KINDS:
        return _bad(f"kind 需为 {'/'.join(IP.KINDS)}")
    limit = min(max(request.args.get("limit", 100, type=int), 1), 500)
    rows = D.list_indicator_versions(kind, limit)
    return jsonify({"items": [_version_brief(r) for r in rows]})


@bp.route("/api/indicators/versions/<int:version_id>")
@login_required
def api_indicator_version_detail(version_id: int):
    row = D.get_indicator_version(version_id)
    if not row:
        return jsonify({"error": "not_found", "message": f"版本 {version_id} 不存在"}), 404
    return jsonify(row)


@bp.route("/api/indicators", methods=["POST"])
@login_required
@csrf_required
def api_indicator_save():
    body = request.get_json(silent=True) or {}
    kind = str(body.get("kind") or "").strip()
    if kind not in IP.KINDS:
        return _bad(f"kind 需为 {'/'.join(IP.KINDS)}")
    params, errs = IP.validate_params(kind, body.get("params"))
    if errs:
        return jsonify({"error": "validation_failed", "message": "；".join(errs),
                        "errors": errs}), 422
    note = str(body.get("note") or "").strip()[:255]
    activate = body.get("activate", True) is not False
    try:
        row = D.create_indicator_version(kind, params, note=note,
                                         created_by=session.get("sf_user") or "system",
                                         activate=activate)
    except Exception as e:  # noqa: BLE001
        log.warning("指标版本保存失败: %s", e)
        return jsonify({"error": "save_failed", "message": str(e)}), 500
    return jsonify({"ok": True, "version": _version_brief(row),
                    "params": row["params"],
                    "message": f"已保存 {kind} {row['version']}"
                               + ("（当前生效）" if activate else "（未激活）")}), 201


@bp.route("/api/indicators/versions/<int:version_id>/activate", methods=["POST"])
@login_required
@csrf_required
def api_indicator_activate(version_id: int):
    try:
        row = D.activate_indicator_version(version_id)
    except ValueError as e:
        return jsonify({"error": "not_found", "message": str(e)}), 404
    except Exception as e:  # noqa: BLE001
        log.warning("指标版本激活失败: %s", e)
        return jsonify({"error": "activate_failed", "message": str(e)}), 500
    log.info("指标版本回滚/激活：%s %s（操作人 %s）",
             row["kind"], row["version"], session.get("sf_user"))
    return jsonify({"ok": True, "version": _version_brief(row),
                    "message": f"已切换到 {row['kind']} {row['version']}，下次运行生效"})


@bp.route("/api/indicators/validate", methods=["POST"])
@login_required
@csrf_required
def api_indicator_validate():
    body = request.get_json(silent=True) or {}
    kind = str(body.get("kind") or "").strip()
    if kind not in IP.KINDS:
        return _bad(f"kind 需为 {'/'.join(IP.KINDS)}")
    params, errs = IP.validate_params(kind, body.get("params"))
    if errs:
        return jsonify({"ok": False, "errors": errs, "message": "；".join(errs)}), 422
    return jsonify({"ok": True, "params": params})