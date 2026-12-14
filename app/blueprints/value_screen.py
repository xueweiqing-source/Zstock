"""烟蒂股每日筛选 API（docs/需求-烟蒂股每日筛选.md §7）

- GET  /api/value-screen/meta            筛选口径与参数（页面展示「本期口径」）
- GET  /api/value-screen/latest          最近一期成功榜单 + stage 统计
- GET  /api/value-screen/runs            历史运行列表
- GET  /api/value-screen/run/<run_id>    单次运行详情（含 stage/params）
- GET  /api/value-screen/item            单只入榜明细 + 分红流水
- POST /api/value-screen/refresh         立即重跑（后台线程，页面轮询 run 状态）
- GET  /api/value-screen/export          榜单 CSV 导出（Excel 直开，带 BOM）
"""
from __future__ import annotations

import csv
import io
import logging
import threading
from urllib.parse import quote

from flask import Blueprint, Response, jsonify, request

import config as C
import db as D
from app.security import csrf_required, login_required
from services import value_screen as VS

log = logging.getLogger("app.value_screen")

bp = Blueprint("value_screen", __name__)

_MARKETS = ("A", "HK")
_GROUPS = ("", "normal", "financial")
_refresh_lock = threading.Lock()
_refreshing = {"on": False}

_COLUMNS = [
    ("rank_no", "组内排名"), ("market", "市场"), ("code", "代码"), ("name", "名称"),
    ("industry", "行业"), ("group_kind", "分组"), ("base_close", "收盘价"),
    ("yield_pct", "股息率%"), ("dps_ttm", "TTM每股分红"), ("div_years", "连续分红年数"),
    ("div_year_basis", "计年口径"), ("gross_margin_pct", "毛利率%"), ("roe_pct", "加权ROE%"),
    ("net_margin_pct", "净利率%"), ("gm_rank_pct", "盈利组内分位"),
    ("nm_rank_pct", "净利率组内分位"), ("score", "综合分"), ("turnover", "成交额"),
    ("mcap", "总市值"), ("note", "备注"),
]


def _market_arg(default: str = "") -> str:
    m = str(request.args.get("market") or default).strip().upper()
    return m if m in _MARKETS else ""


def _int_arg(key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(request.args.get(key) or default)
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _sort_args() -> tuple:
    by = str(request.args.get("sort_by") or "").strip()
    d = str(request.args.get("sort_dir") or "").strip().lower()
    if by not in D._VSI_SORTABLE or d not in ("asc", "desc"):
        return "", ""
    return by, d


def _items_payload(run: dict, market: str, group_kind: str, limit: int, offset: int,
                   sort_by: str = "", sort_dir: str = "") -> dict:
    run_id = run["run_id"] if run else ""
    trade_date = str(run["trade_date"])[:10] if run else ""
    items = D.list_value_screen_items(run_id=run_id, trade_date=trade_date, market=market,
                                      group_kind=group_kind, limit=limit, offset=offset,
                                      sort_by=sort_by, sort_dir=sort_dir)
    total = D.count_value_screen_items(run_id=run_id, trade_date=trade_date, market=market,
                                       group_kind=group_kind)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@bp.route("/api/value-screen/meta")
@login_required
def api_meta():
    cfg = C.load_system_config()
    p = VS.params_from_config(cfg)
    return jsonify({
        "ok": True,
        "params": p,
        "refreshing": _refreshing["on"],
        "rules": [
            f"连续现金分红 ≥ {p['div_years']} 年（A股按除权除息日年度，港股按财报年度）",
            f"股息率 > {p['yield_min']}%（TTM 每股分红 ÷ 当日收盘价）",
            f"盈利质量同行前 {100 - p['peer_pct']:.0f}%（一般行业用毛利率+净利率，金融用加权ROE+净利率；"
            f"同行样本<{p['peer_min']} 只时降级为中位数门槛，并另按 ROE≥{VS._FLOOR_ROE:.0f}%、"
            f"净利率≥{VS._FLOOR_NM:.0f}% 复核）",
            f"成交额门槛：A股 {p['turnover_a'] / 10000:.0f} 万元、港股 {p['turnover_hk'] / 10000:.0f} 万港元",
        ],
        "weights": {"yield": p["weights"][0], "div_years": p["weights"][1],
                    "margin": p["weights"][2], "net_margin": p["weights"][3]},
        "notes": [
            "港股无批量分红/财务接口，逐只抓取并本地缓存；缓存未覆盖的标的本轮不入榜，"
            "冷启动请先执行 deploy/value_screen.py --backfill-dividend。",
            f"TTM 分红是上一完整年度 {VS._SPECIAL_RATIO:.1f} 倍以上、或方案明示特别股息的，"
            "备注会标「股息率需复核」，需人工确认后按常态股息率看待。",
            "达标股全部入榜，不截断；排名在 (市场, 分组) 内按综合分降序。",
        ],
    })


@bp.route("/api/value-screen/latest")
@login_required
def api_latest():
    market = _market_arg()
    group_kind = str(request.args.get("group_kind") or "").strip()
    if group_kind not in _GROUPS:
        group_kind = ""
    limit = _int_arg("limit", 200, 1, 500)
    offset = _int_arg("offset", 0, 0, 100000)
    run = D.latest_value_screen_run(market)
    if not run:
        return jsonify({"ok": True, "run": None, "items": [], "total": 0,
                        "message": "尚无成功运行记录，点「立即重跑」开始第一次筛选"})
    payload = _items_payload(run, market, group_kind, limit, offset, *_sort_args())
    return jsonify({"ok": True, "run": run, **payload})


@bp.route("/api/value-screen/runs")
@login_required
def api_runs():
    return jsonify({"ok": True, "runs": D.list_value_screen_runs(_int_arg("limit", 30, 1, 200))})


@bp.route("/api/value-screen/run/<run_id>")
@login_required
def api_run(run_id: str):
    run = D.get_value_screen_run(run_id)
    if not run:
        return jsonify({"ok": False, "message": "运行记录不存在"}), 404
    market = _market_arg()
    group_kind = str(request.args.get("group_kind") or "").strip()
    if group_kind not in _GROUPS:
        group_kind = ""
    payload = _items_payload(run, market, group_kind, _int_arg("limit", 200, 1, 500),
                             _int_arg("offset", 0, 0, 100000), *_sort_args())
    return jsonify({"ok": True, "run": run, **payload})


@bp.route("/api/value-screen/item")
@login_required
def api_item():
    code = str(request.args.get("code") or "").strip()
    market = str(request.args.get("market") or "").strip().upper()
    if not code or market not in ("SH", "SZ", "BJ", "HK"):
        return jsonify({"ok": False, "message": "需提供 code 与 market（SH/SZ/BJ/HK）"}), 400
    run_id = str(request.args.get("run_id") or "").strip()
    if not run_id:
        latest = D.latest_value_screen_run("HK" if market == "HK" else "A")
        run_id = latest["run_id"] if latest else ""
    item = D.get_value_screen_item(run_id, market, code) if run_id else None
    return jsonify({"ok": True, "run_id": run_id, "item": item,
                    "dividends": D.dividend_history_of(code, market)})


@bp.route("/api/value-screen/refresh", methods=["POST"])
@login_required
@csrf_required
def api_refresh():
    body = request.get_json(silent=True) or {}
    raw = str(body.get("markets") or "A,HK")
    markets = tuple(m.strip().upper() for m in raw.split(",") if m.strip().upper())
    bad = [m for m in markets if m not in _MARKETS]
    if bad or not markets:
        return jsonify({"ok": False, "message": "markets 需为 A,HK 的子集"}), 400
    if _refreshing["on"]:
        return jsonify({"ok": False, "message": "上一轮筛选仍在进行，请稍候"}), 409
    # gunicorn 多 worker 时进程内标记不共享，再用 run 记录挡一次跨进程并发
    trade_date = C.now_bj().date()
    run_id = f"vs_{trade_date.strftime('%Y%m%d')}"
    existing = D.get_value_screen_run(run_id)
    if existing and existing.get("status") == "running":
        started = str(existing.get("started_at") or "")
        return jsonify({"ok": False, "run_id": run_id, "started_at": started,
                        "message": f"已有一轮筛选在跑（{started}），请稍候"}), 409

    def _job():
        with _refresh_lock:
            _refreshing["on"] = True
            try:
                res = VS.run_screen(markets=markets, trade_date=trade_date,
                                    hk_fetch_limit=int(body.get("hk_fetch_limit") or 400))
                log.info("手动筛选完成 %s：%s", run_id, res.get("counts"))
            except Exception:      # noqa: BLE001
                log.exception("手动筛选失败 %s", run_id)
                try:
                    D.finish_value_screen_run(run_id, "failed", {}, "手动执行异常，详见服务日志")
                except Exception:  # noqa: BLE001
                    pass
            finally:
                _refreshing["on"] = False

    threading.Thread(target=_job, daemon=True, name="value-screen-refresh").start()
    return jsonify({"ok": True, "run_id": run_id, "trade_date": trade_date.isoformat(),
                    "markets": list(markets), "message": "已启动，约 3-10 分钟完成"})


@bp.route("/api/value-screen/export")
@login_required
def api_export():
    run_id = str(request.args.get("run_id") or "").strip()
    run = D.get_value_screen_run(run_id) if run_id else D.latest_value_screen_run(_market_arg())
    if not run:
        return jsonify({"ok": False, "message": "无可导出的运行记录"}), 404
    market = _market_arg()
    group_kind = str(request.args.get("group_kind") or "").strip()
    if group_kind not in _GROUPS:
        group_kind = ""
    items = D.list_value_screen_items(run_id=run["run_id"],
                                      trade_date=str(run["trade_date"])[:10],
                                      market=market, group_kind=group_kind,
                                      limit=5000, offset=0)
    buf = io.StringIO()
    buf.write("\ufeff")                     # BOM：Excel 直接双击不乱码
    w = csv.writer(buf)
    w.writerow([label for _k, label in _COLUMNS] + ["交易日"])
    for it in items:
        w.writerow([it.get(k) for k, _l in _COLUMNS] + [str(it.get("trade_date") or "")[:10]])
    name = (f"烟蒂股榜单_{str(run['trade_date'])[:10]}"
            f"{'_' + market if market else ''}.csv")
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f"attachment; filename=value_screen.csv; "
                             f"filename*=UTF-8''{quote(name)}"})
