"""自选池与分组 API（PRD §6.2.4 / §6.4.1，D8 多分组）

自选（6 条）：
- GET    /api/watchlist?group_id=      → items（实时+衍生+预测联动+group_ids）+ groups + 刷新元信息
- POST   /api/watchlist                → 幂等添加（已存在合并 group_ids）
- DELETE /api/watchlist/<id>           → 删自选（级联清关联）
- PATCH  /api/watchlist/<id>           → group_ids 全量替换 / note / sort_order
- POST   /api/watchlist/batch          → delete / add_to_group / remove_from_group
- GET    /api/watchlist/quotes         → 轻量轮询（只回价格类字段）

分组（5 条）：
- GET    /api/groups                   → [{id,name,sort_order,is_default,count}]
- POST   /api/groups                   → 新建（重名 400）
- PATCH  /api/groups/<id>              → 重命名 / 排序
- DELETE /api/groups/<id>              → 只解除关联；无组标的回落默认组；默认组 400
- GET    /api/groups/<id>/stocks       → 组内个股（字段同自选池）

设计要点：
- 行情走 services/watchlist_quotes（TTL+singleflight+stale 降级），API 层不直接打外网
- 兜底规则（§6.2.2）：移出全部分组 → 自动回落默认组，在 DAO 层统一保证
- 单用户（D2）：不带 user_id；写操作全部 CSRF
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint, jsonify, request

import config as C
import db as D
from app.security import csrf_required, login_required
from services import watchlist_quotes as WQ

log = logging.getLogger("app.watchlist")

bp = Blueprint("watchlist", __name__)

_VALID_MARKETS = D.VALID_MARKETS
_BATCH_ACTIONS = ("delete", "add_to_group", "remove_from_group")


def _bad(msg: str, code: int = 400):
    return jsonify({"error": "bad_request", "message": msg}), code


def _group_brief(g: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": g["id"], "name": g["name"], "sort_order": g["sort_order"],
            "is_default": bool(g.get("is_default")), "count": int(g.get("count") or 0)}


def _parse_group_id(raw: Any) -> Optional[int]:
    """group_id 参数：空 → None（全部）；非法 → 抛 ValueError。"""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError("group_id 必须是整数")


def _parse_ids(raw: Any) -> List[int]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("ids 必须是非空数组")
    if len(raw) > 500:
        raise ValueError("单次批量最多 500 条")
    try:
        return [int(i) for i in raw]
    except (TypeError, ValueError):
        raise ValueError("ids 必须全部是整数")


# ============================================================
# 自选
# ============================================================

@bp.route("/api/watchlist")
@login_required
def api_watchlist():
    D.init_db()
    try:
        gid = _parse_group_id(request.args.get("group_id"))
    except ValueError as e:
        return _bad(str(e))
    if gid is not None and not D.get_watch_group(gid):
        return _bad(f"分组 {gid} 不存在")
    watches = D.list_watchlist(gid)
    groups = [_group_brief(g) for g in D.list_watch_groups()]
    if not watches:
        # 空池不打外网（没有标的可拉），刷新间隔仍按系统配置下发（PRD §9.2）
        return jsonify({"items": [], "groups": groups, "total": 0,
                        "fetched_at": None, "is_stale": False,
                        "next_refresh_sec": int(C.load_system_config()["watch_refresh_sec"]),
                        "trading": None})
    try:
        body = WQ.build_items(watches)
    except Exception as e:  # noqa: BLE001
        log.warning("自选行情合成失败: %s", e)
        return jsonify({"error": "quotes_failed", "message": str(e)}), 500
    body["groups"] = groups
    body["total"] = len(body["items"])
    return jsonify(body)


@bp.route("/api/watchlist/quotes")
@login_required
def api_watchlist_quotes():
    """轻量轮询专用：只回价格类字段（5s 轮询不背 43 字段 × N 只的响应体）。"""
    watches = D.list_watchlist()
    if not watches:
        # 空池不打外网，但刷新间隔仍按系统配置下发（PRD §9.2，不写死默认值）
        refresh = int(C.load_system_config()["watch_refresh_sec"])
        return jsonify({"items": [], "fetched_at": None, "is_stale": False,
                        "next_refresh_sec": refresh, "trading": None})
    pairs = [(w["market"], w["code"]) for w in watches]
    pack = WQ.get_watchlist_quotes(pairs)
    return jsonify(WQ.slim_quotes(pack, watches))


@bp.route("/api/watchlist", methods=["POST"])
@login_required
@csrf_required
def api_watchlist_add():
    body = request.get_json(silent=True) or {}
    code = str(body.get("code") or "").strip().upper()
    market = str(body.get("market") or "").strip().upper()
    if not code or not market:
        return _bad("code / market 不能为空")
    if market not in _VALID_MARKETS:
        return _bad(f"不支持的市场: {market}（可选 {'/'.join(_VALID_MARKETS)}）")
    # 美股 BRK.B / BRK_B 的点号与下划线属于代码本身，不能按 isalnum 拒掉
    if not D.valid_stock_code(market, code):
        return _bad("code 格式非法")
    gids_raw = body.get("group_ids")
    if gids_raw is not None and not isinstance(gids_raw, list):
        return _bad("group_ids 必须是数组")
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return _bad("note 必须是字符串")
    # 名称：优先主数据（权威），其次请求体，最后行情兜底由列表页补
    name = str(body.get("name") or "").strip()
    try:
        master = D.search_stocks(code, market=(market,), limit=1, status="all")
        if master and master[0].get("code", "").upper() == code:
            name = master[0].get("name") or name
    except Exception:  # noqa: BLE001  主数据缺失不阻塞添加
        pass
    try:
        row = D.add_watchlist(code, market, name=name, group_ids=gids_raw, note=note)
    except ValueError as e:
        return _bad(str(e))
    except Exception as e:  # noqa: BLE001
        log.warning("添加自选失败: %s", e)
        return jsonify({"error": "save_failed", "message": str(e)}), 500
    return jsonify({"ok": True, "item": {"id": row["id"], "code": row["code"],
                                         "market": row["market"], "name": row.get("name"),
                                         "group_ids": row["group_ids"]},
                    "message": "已保存自选（重复添加幂等，分组合并）"}), 201


@bp.route("/api/watchlist/<int:watch_id>", methods=["DELETE"])
@login_required
@csrf_required
def api_watchlist_delete(watch_id: int):
    if not D.delete_watchlist(watch_id):
        return jsonify({"error": "not_found", "message": f"自选 {watch_id} 不存在"}), 404
    return jsonify({"ok": True, "message": "已删除自选（分组关联一并清除）"})


@bp.route("/api/watchlist/<int:watch_id>", methods=["PATCH"])
@login_required
@csrf_required
def api_watchlist_patch(watch_id: int):
    body = request.get_json(silent=True) or {}
    gids = body.get("group_ids")
    if gids is not None and not isinstance(gids, list):
        return _bad("group_ids 必须是数组")
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return _bad("note 必须是字符串")
    sort_order = body.get("sort_order")
    if sort_order is not None:
        try:
            sort_order = int(sort_order)
        except (TypeError, ValueError):
            return _bad("sort_order 必须是整数")
    try:
        row = D.update_watchlist(watch_id, group_ids=gids, note=note, sort_order=sort_order)
    except ValueError as e:
        msg = str(e)
        code = 404 if "不存在" in msg and f"自选 {watch_id}" in msg else 400
        return jsonify({"error": "not_found" if code == 404 else "bad_request",
                        "message": msg}), code
    return jsonify({"ok": True, "item": {"id": row["id"], "group_ids": row["group_ids"],
                                         "note": row.get("note"),
                                         "sort_order": row.get("sort_order")}})


@bp.route("/api/watchlist/batch", methods=["POST"])
@login_required
@csrf_required
def api_watchlist_batch():
    body = request.get_json(silent=True) or {}
    action = str(body.get("action") or "").strip()
    if action not in _BATCH_ACTIONS:
        return _bad(f"action 需为 {'/'.join(_BATCH_ACTIONS)}")
    try:
        ids = _parse_ids(body.get("ids"))
        gid = _parse_group_id(body.get("group_id"))
        result = D.batch_watchlist(action, ids, group_id=gid)
    except ValueError as e:
        return _bad(str(e))
    msg = {"delete": f"已删除 {result['affected']} 条自选",
           "add_to_group": f"已加入分组（{result['affected']} 条新增关联，其余幂等跳过）",
           "remove_from_group": f"已移出分组（{result['affected']} 条关联）"}[action]
    if result.get("fallback"):
        msg += f"；{result['fallback']} 条无组标的已回落默认分组"
    return jsonify({"ok": True, **result, "message": msg})


# ============================================================
# 分组
# ============================================================

@bp.route("/api/groups")
@login_required
def api_groups():
    D.init_db()
    return jsonify({"items": [_group_brief(g) for g in D.list_watch_groups()]})


@bp.route("/api/groups", methods=["POST"])
@login_required
@csrf_required
def api_group_create():
    body = request.get_json(silent=True) or {}
    try:
        g = D.create_watch_group(str(body.get("name") or ""))
    except ValueError as e:
        return _bad(str(e))
    return jsonify({"ok": True, "group": _group_brief({**g, "count": 0}),
                    "message": f"分组「{g['name']}」已创建"}), 201


@bp.route("/api/groups/<int:group_id>", methods=["PATCH"])
@login_required
@csrf_required
def api_group_patch(group_id: int):
    body = request.get_json(silent=True) or {}
    name = body.get("name")
    if name is not None and not isinstance(name, str):
        return _bad("name 必须是字符串")
    sort_order = body.get("sort_order")
    if sort_order is not None:
        try:
            sort_order = int(sort_order)
        except (TypeError, ValueError):
            return _bad("sort_order 必须是整数")
    try:
        g = D.update_watch_group(group_id, name=name, sort_order=sort_order)
    except ValueError as e:
        msg = str(e)
        code = 404 if f"分组 {group_id} 不存在" in msg else 400
        return jsonify({"error": "not_found" if code == 404 else "bad_request",
                        "message": msg}), code
    return jsonify({"ok": True, "group": _group_brief(g)})


@bp.route("/api/groups/<int:group_id>", methods=["DELETE"])
@login_required
@csrf_required
def api_group_delete(group_id: int):
    try:
        result = D.delete_watch_group(group_id)
    except ValueError as e:
        msg = str(e)
        code = 404 if "不存在" in msg else 400
        return jsonify({"error": "not_found" if code == 404 else "bad_request",
                        "message": msg}), code
    msg = f"分组「{result['deleted']}」已删除（自选记录保留）"
    if result.get("fallback"):
        msg += f"；{result['fallback']} 条无组标的已回落默认分组"
    return jsonify({"ok": True, **result, "message": msg})


@bp.route("/api/groups/<int:group_id>/stocks")
@login_required
def api_group_stocks(group_id: int):
    g = D.get_watch_group(group_id)
    if not g:
        return jsonify({"error": "not_found", "message": f"分组 {group_id} 不存在"}), 404
    watches = D.list_watchlist(group_id)
    if not watches:
        return jsonify({"group": _group_brief({**g, "count": 0}), "items": [],
                        "fetched_at": None, "is_stale": False,
                        "next_refresh_sec": int(C.load_system_config()["watch_refresh_sec"]),
                        "trading": None})
    body = WQ.build_items(watches)
    body["group"] = _group_brief({**g, "count": len(watches)})
    return jsonify(body)