"""股票池 API（PRD §6.3.4）—— stock_master 全量主数据的读取与同步入口

- `GET  /api/pool/stocks?market=&hot=&q=&page=&page_size=&sort=&order=`
        → `{total, items, page, page_size, counts, sync_at}`
- `GET  /api/pool/stats`   → 各市场覆盖情况（同步是否正常、拼音/热点覆盖）
- `POST /api/pool/sync`    → 手动触发全量同步（CSRF + 1 次/10min 限流）

设计要点：
- **读取路径只查本地库**：全量 A 股 5935 / 港股 2932 / 美股 13890，实时打外网不可能满足
  P95 < 300ms（PRD §6.3.2），所以搜索与列表全部走 `stock_master`
- **同步是后台动作**：228 页 × 0.35s 限速约 80s，HTTP 请求里同步执行会超网关超时，
  所以 POST 只投递后台线程并立刻返回，进度看 `/api/pool/stats` 的 `sync_at`
- 本地库搜不到时**不伪造**：返回空列表 + `hint` 提示"本地库无匹配，可先同步主数据"
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict

from flask import Blueprint, jsonify, request

import db as D
from app.security import csrf_required, login_required

log = logging.getLogger("app.pool")

bp = Blueprint("pool", __name__)

# 市场筛选 → 库内 market 值（A 股含北交所）
MARKET_FILTERS = {
    "a": ("SH", "SZ", "BJ"),
    "hk": ("HK",),
    "us": ("US",),
    "kr": ("KR",),
}

# 口径受限的市场（P1-3）：**宁可返回空表 + 说清原因，也不给虚构数据**
#
# 韩国 KOSPI 是 PRD §6.3 明确要求"诚实标注受限"的一项：东财/腾讯的韩股个股接口
# 不稳定（实测多数代码无返回或返回错位票），主数据同步也只覆盖 A/HK/US。
# 所以这里不做"尽力而为"的个股列表 —— 那只会产出一堆看起来正确、实际对不上的行。
# 指数不受影响：首页「亚太」栏的 KOSPI 由东财指数接口提供，与个股是两个源。
MARKET_LIMITS = {
    "kr": ("韩国 KOSPI 个股数据源（东财/腾讯）不稳定，本期不提供个股列表，"
           "以免返回对不上的行情。指数不受影响：首页「亚太」栏的 KOSPI 指数照常显示。"
           "如需跟踪个别韩股，可用「自选」按代码手动添加并自行核对代码有效性。"),
}

SORT_FIELDS = {"code", "name", "market", "hot_rank", "list_date"}

SYNC_COOLDOWN = 600          # 手动同步限流：10 分钟
_sync_lock = threading.Lock()
_last_sync_at = 0.0
_sync_state: Dict[str, Any] = {"running": False, "last_result": None}


def _resolve_market(raw: str):
    """返回 `(market_clause_values, error)`。空串表示不过滤。"""
    key = (raw or "").strip().lower()
    if not key:
        return None, None
    if key in MARKET_FILTERS:
        return MARKET_FILTERS[key], None
    # 兼容直接传库内值（SH / HK / US…）
    upper = key.upper()
    if upper in ("SH", "SZ", "BJ", "HK", "US", "KR"):
        return (upper,), None
    return None, f"不支持的市场: {raw}（可选 a/hk/us/kr）"


def _item(r: Dict) -> Dict:
    return {
        "code": r.get("code"),
        "market": r.get("market"),
        "name": r.get("name"),
        "name_pinyin": r.get("name_pinyin"),
        "currency": r.get("currency"),
        "industry": r.get("industry"),
        "lot_size": r.get("lot_size"),
        "is_st": int(r.get("is_st") or 0),
        "is_hot": int(r.get("is_hot") or 0),
        "hot_rank": r.get("hot_rank"),
        "hot_source": r.get("hot_source"),
        "status": r.get("status") or "active",
    }


def _sync_at() -> Any:
    rows = D.stock_master_stats()
    stamps = [r["last_sync"] for r in rows if r.get("last_sync")]
    return max(stamps) if stamps else None


@bp.route("/api/pool/stocks")
@login_required
def api_pool_stocks():
    market_raw = request.args.get("market") or ""
    markets, err = _resolve_market(market_raw)
    if err:
        return jsonify({"error": "bad_request", "message": err}), 400

    q = (request.args.get("q") or "").strip()
    hot_only = request.args.get("hot", type=int) == 1
    page = max(request.args.get("page", 1, type=int), 1)
    page_size = min(max(request.args.get("page_size", 20, type=int), 1), 100)
    sort = request.args.get("sort") or "code"
    order = request.args.get("order") or "asc"
    if sort not in SORT_FIELDS:
        sort = "code"
    # 默认只看在市标的；`status=all` 显式查看停牌/退市（东财清单里含已退市股）
    status = (request.args.get("status") or "active").strip().lower()
    if status not in ("active", "all", "suspended", "delisted"):
        status = "active"

    try:
        search_capped = False
        if q:
            # 搜索不分页：命中量天然很小，分页反而让"边打字边筛选"变得别扭。
            # 但 total 不能等于「本页条数」，否则前端会显示"共 10 条"而实际有几百条。
            # 多抓一批用于统计，返回仍按 page_size 截断，并在 total 触顶时标 `truncated`。
            probe = min(max(page_size * 5, 50), 200)
            rows = D.search_stocks(q, market=markets or "", limit=probe, status=status)
            total = len(rows)
            search_capped = total >= probe
            items = rows[:page_size]
        elif hot_only:
            items = D.list_hot_stocks(market=markets or "", limit=page_size, status=status)
            total = D.count_stocks(market=markets or "", hot_only=True, status=status)
        else:
            items = D.list_stocks(market=markets or "", limit=page_size,
                                  offset=(page - 1) * page_size,
                                  sort=sort, order=order, status=status)
            total = D.count_stocks(market=markets or "", status=status)
    except Exception as e:  # noqa: BLE001
        log.warning("股票池查询失败: %s", e)
        return jsonify({"error": "query_failed", "message": str(e)}), 500

    payload = {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_item(r) for r in items],
        "sync_at": _sync_at(),
        "syncing": _sync_state["running"],
    }
    if q:
        payload["query"] = q
        if search_capped:
            # 命中数超过探测上限：total 只是下界，如实标注而不是给出假的精确值
            payload["truncated"] = True
    if not items and q:
        payload["hint"] = ("本地主数据无匹配。若尚未同步过全量清单，"
                           "先执行 deploy/sync_stock_master.py 或调用 POST /api/pool/sync")
    # 受限市场：把原因随数据一起下发，前端不必自己硬编码这段文案
    limit_note = MARKET_LIMITS.get((market_raw or "").strip().lower())
    if limit_note:
        payload["market_limit"] = limit_note
        payload["market_limited"] = True
        if not items and not q:
            payload["hint"] = limit_note
    return jsonify(payload)


@bp.route("/api/pool/stats")
@login_required
def api_pool_stats():
    try:
        rows = D.stock_master_stats()
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": "query_failed", "message": str(e)}), 500
    return jsonify({
        "markets": [{
            "market": r["market"],
            "total": int(r["total"] or 0),
            "active": int(r["active"] or 0),
            "suspended": int(r["suspended"] or 0),
            "delisted": int(r["delisted"] or 0),
            "hot": int(r["hot"] or 0),
            "st": int(r["st"] or 0),
            "with_pinyin": int(r["with_pinyin"] or 0),
            "last_sync": r["last_sync"],
        } for r in rows],
        "sync_at": _sync_at(),
        "syncing": _sync_state["running"],
        "last_result": _sync_state["last_result"],
    })


def _run_sync(markets) -> None:
    """后台同步线程主体：延迟导入，避免 Flask 启动时就拉起 provider 依赖。"""
    global _sync_state
    _sync_state["running"] = True
    try:
        import subprocess
        import sys
        cmd = [sys.executable, "deploy/sync_stock_master.py",
               "--markets", ",".join(markets)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        _sync_state["last_result"] = {
            "ok": proc.returncode == 0,
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tail": (proc.stdout or proc.stderr or "")[-2000:],
        }
        log.info("后台同步完成 rc=%s", proc.returncode)
    except Exception as e:  # noqa: BLE001
        log.warning("后台同步失败: %s", e)
        _sync_state["last_result"] = {"ok": False, "message": str(e)}
    finally:
        _sync_state["running"] = False


@bp.route("/api/pool/sync", methods=["POST"])
@login_required
@csrf_required
def api_pool_sync():
    global _last_sync_at
    now = time.time()
    if _sync_state["running"]:
        return jsonify({"ok": False, "message": "同步正在进行中"}), 429
    if now - _last_sync_at < SYNC_COOLDOWN:
        wait = int(SYNC_COOLDOWN - (now - _last_sync_at))
        return jsonify({"ok": False, "throttled": True,
                        "message": f"手动同步限流，请 {wait}s 后再试"}), 429
    body = request.get_json(silent=True) or {}
    raw = (body.get("markets") or "A,HK")
    markets = [m.strip().upper() for m in str(raw).split(",") if m.strip()]
    bad = [m for m in markets if m not in ("A", "HK", "US")]
    if bad or not markets:
        return jsonify({"ok": False, "message": f"不支持的市场: {bad}"}), 400

    if not _sync_lock.acquire(blocking=False):
        return jsonify({"ok": False, "message": "同步正在进行中"}), 429
    try:
        _last_sync_at = now
        threading.Thread(target=_run_sync, args=(markets,), daemon=True).start()
    finally:
        _sync_lock.release()
    return jsonify({"ok": True, "started": True, "markets": markets,
                    "message": "同步已在后台启动，进度见 /api/pool/stats"}), 202
