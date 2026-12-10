"""回测 API：汇总 + 全池回测 + 单标的策略回测 + **异步回测任务（M3）**

2.0 改造（PRD §8.2.3）：回测从"同步 HTTP + 内存缓存"改为"建任务 → worker 执行 → 轮询结果"。
同步接口（`/api/backtest/pool`、`/api/backtest/stock/...`）保留为兼容层，
异步任务走 `bt_runs` 系列，结果持久化到 `bt_metrics` / `bt_equity` / `bt_trades` / `bt_per_stock`。

异步的价值不在"更快"，而在**可回溯**：每次回测的参数快照、曲线、交易明细都留在库里，
可以横向对比、可以复现，而不是算完就随进程内存消失。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, Tuple

from flask import Blueprint, jsonify, request

import backtest as B
import db as D
from app.security import csrf_required, login_required

log = logging.getLogger("app.backtest")

bp = Blueprint("backtest", __name__)

_pool_cache: dict = {}      # {cache_key: (ts, report)} 全池回测结果 5min 内存缓存

MAX_ACTIVE_RUNS = 5         # 同时在队列/执行的异步任务上限，防止把 worker 排队塞爆
VALID_TYPES = ("single", "pool")
VALID_STRATEGIES = ("ma", "rsi", "pred")


@bp.route("/api/backtest")
@login_required
def api_backtest():
    D.init_db()
    return jsonify(D.backtest_summary())


# ============================================================
# 异步回测任务（M3）
# ============================================================

def _bad(msg: str, code: int = 400):
    return jsonify({"error": "bad_request", "message": msg}), code


def _parse_create_payload(body: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """校验并规整创建参数，返回 `(cfg, error)`。**校验失败必须给出具体原因**，
    否则前端只能提示"参数错误"，用户不知道是 fast/slow 还是日期的问题。"""
    run_type = str(body.get("type") or "single").lower()
    if run_type not in VALID_TYPES:
        return {}, f"type 需为 {'/'.join(VALID_TYPES)}"

    strategy = str(body.get("strategy") or "ma").lower()
    if run_type == "single" and strategy not in VALID_STRATEGIES:
        return {}, f"strategy 需为 {'/'.join(VALID_STRATEGIES)}"
    if run_type == "pool":
        strategy = "pred"      # 全池固定预测跟随

    if run_type == "single":
        code = str(body.get("code") or "").strip()
        market = str(body.get("market") or "").strip().upper()
        if not code or not code.isalnum() or len(code) > 8:
            return {}, "code 非法（字母数字，最长 8 位）"
        if market not in ("SH", "SZ", "BJ", "HK"):
            return {}, "market 需为 SH/SZ/BJ/HK"
        universe: Dict[str, Any] = {"code": code, "market": market}
    else:
        universe = {"mode": "all"}

    params_raw = body.get("params") or {}
    if not isinstance(params_raw, dict):
        return {}, "params 必须是对象"
    params = {k: v for k, v in params_raw.items()
              if k in ("fast", "slow", "rsi_period", "rsi_low", "rsi_high", "weighted")}
    if strategy == "ma":
        params.setdefault("fast", 5)
        params.setdefault("slow", 20)
        try:
            fast, slow = int(params["fast"]), int(params["slow"])
        except (TypeError, ValueError):
            return {}, "fast/slow 必须是整数"
        if not (2 <= fast <= 250 and 3 <= slow <= 250) or fast >= slow:
            return {}, "要求 2 <= fast < slow <= 250"
        params.update(fast=fast, slow=slow)
    elif strategy == "rsi":
        params.setdefault("rsi_period", 14)
        params.setdefault("rsi_low", 30.0)
        params.setdefault("rsi_high", 70.0)
        try:
            period = int(params["rsi_period"])
            low, high = float(params["rsi_low"]), float(params["rsi_high"])
        except (TypeError, ValueError):
            return {}, "rsi 参数必须是数字"
        if not (2 <= period <= 100) or not (1 <= low < high <= 99):
            return {}, "rsi 要求 2<=period<=100、1<=low<high<=99"
        params.update(rsi_period=period, rsi_low=low, rsi_high=high)

    def _num(key, default, lo, hi):
        try:
            f = float(body.get(key, default))
        except (TypeError, ValueError):
            raise ValueError(f"{key} 必须是数字")
        if not (lo <= f <= hi):
            raise ValueError(f"{key} 需在 {lo}~{hi} 之间")
        return f

    try:
        init_cash = _num("init_cash", 1_000_000, 1000, 1e10)
        commission = _num("commission", 0.0003, 0, 0.01)
        stamp_tax = _num("stamp_tax", 0.0005, 0, 0.01)
        slippage_bps = _num("slippage_bps", 0.0, 0, 100)
        stop_loss_pct = _num("stop_loss_pct", 0.0, 0, 50)
    except ValueError as e:
        return {}, str(e)

    start_date = (body.get("start_date") or "").strip() or None
    end_date = (body.get("end_date") or "").strip() or None
    for d in (start_date, end_date):
        if d and (len(d) != 10 or d[4] != "-" or d[7] != "-"):
            return {}, "日期格式需为 YYYY-MM-DD"
    if start_date and end_date and start_date > end_date:
        return {}, "start_date 不能晚于 end_date"

    name = str(body.get("name") or "").strip()[:120]
    if not name:
        name = (f"{universe.get('market', '')}{universe.get('code', '')} {strategy}"
                if run_type == "single" else "全池预测跟随")
        if stop_loss_pct:
            name += f" 止损{stop_loss_pct:g}%"

    # 指标版本绑定（PRD §8.1.3）：显式传 id 用指定版本，缺省绑当前 active rule 版本。
    # 版本不存在必须报错——静默落 None 会让"可复现"变成空话。
    iv_id = body.get("indicator_version_id")
    if iv_id is not None and iv_id != "":
        try:
            iv_id = int(iv_id)
        except (TypeError, ValueError):
            return {}, "indicator_version_id 必须是整数"
        if not D.get_indicator_version(iv_id):
            return {}, f"指标版本 {iv_id} 不存在"
    else:
        iv_id = None

    return {
        "name": name,
        "type": run_type,
        "strategy": strategy,
        "params": params,
        "universe": universe,
        "indicator_version_id": iv_id,
        "start_date": start_date,
        "end_date": end_date,
        "init_cash": init_cash,
        "commission": commission,
        "stamp_tax": stamp_tax,
        "slippage_bps": slippage_bps,
        "stop_loss_pct": stop_loss_pct,
    }, ""


def _freeze_indicator_snapshot(cfg: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """创建时刻冻结 technical + rule 两组参数快照，返回 `(snapshot, error)`。

    - rule 版本：显式绑定的 indicator_version_id 优先（须为 rule 组），否则当前 active；
    - technical 版本：当前 active（technical 组独立演进，快照里记录其版本号）；
    - 无库/无版本时回落默认值并在快照里标 `versions.*=null`，如实说明未绑定。
    快照一旦落库即不可变：worker 重跑、参数回滚都不影响本任务复现。
    """
    import indicator_params as IP
    snap: Dict[str, Any] = {"technical": IP.defaults("technical"),
                            "rule": IP.defaults("rule"),
                            "versions": {"technical": None, "rule": None}}
    try:
        iv_id = cfg.get("indicator_version_id")
        rule_row = D.get_indicator_version(iv_id) if iv_id else D.get_active_indicator("rule")
        if iv_id and rule_row and rule_row.get("kind") != "rule":
            return {}, f"版本 {iv_id} 是 {rule_row.get('kind')} 组，回测绑定需选 rule（分析规则）版本"
        if rule_row:
            snap["rule"] = IP.merge_active("rule", rule_row.get("params"))
            snap["versions"]["rule"] = {"id": rule_row["id"], "version": rule_row["version"]}
            cfg["indicator_version_id"] = rule_row["id"]
        tech_row = D.get_active_indicator("technical")
        if tech_row:
            snap["technical"] = IP.merge_active("technical", tech_row.get("params"))
            snap["versions"]["technical"] = {"id": tech_row["id"], "version": tech_row["version"]}
    except Exception as e:  # noqa: BLE001  库不可达 → 默认值快照，不阻塞创建
        log.warning("指标快照冻结失败（回落默认参数）: %s", e)
    return snap, ""


@bp.route("/api/backtest/runs", methods=["POST"])
@login_required
@csrf_required
def api_bt_create():
    body = request.get_json(silent=True) or {}
    cfg, err = _parse_create_payload(body)
    if err:
        return _bad(err)

    snap, err = _freeze_indicator_snapshot(cfg)
    if err:
        return _bad(err)
    cfg["indicator_snapshot"] = snap

    # 队列保护：worker 单并发消费，堆太多任务只会让用户等更久（也让 OOM 风险翻倍）
    with D.get_conn() as conn:
        active = D._rows(D._exec(conn,
            "SELECT COUNT(*) AS n FROM bt_runs WHERE status IN ('pending','running')"))[0]["n"]
    if int(active or 0) >= MAX_ACTIVE_RUNS:
        return jsonify({"error": "too_many_runs",
                        "message": f"已有 {active} 个任务在队列/执行中（上限 {MAX_ACTIVE_RUNS}），"
                                   "等前面的跑完再提交"}), 429

    try:
        run_id = D.create_bt_run(cfg)
    except Exception as e:  # noqa: BLE001
        log.warning("创建回测任务失败: %s", e)
        return jsonify({"error": "create_failed", "message": str(e)}), 500

    return jsonify({"ok": True, "id": run_id, "name": cfg["name"],
                    "status": "pending",
                    "indicator_version_id": cfg.get("indicator_version_id"),
                    "indicator_versions": snap.get("versions"),
                    "message": "任务已入队，worker 会在一轮轮询内接手"}), 201


@bp.route("/api/backtest/runs")
@login_required
def api_bt_list():
    status = (request.args.get("status") or "").strip().lower()
    if status and status not in D.BT_RUN_STATUSES:
        return _bad(f"status 需为 {'/'.join(D.BT_RUN_STATUSES)}")
    type_ = (request.args.get("type") or "").strip().lower()
    if type_ and type_ not in VALID_TYPES:
        return _bad(f"type 需为 {'/'.join(VALID_TYPES)}")
    page = request.args.get("page", 1, type=int)
    page_size = request.args.get("page_size", 20, type=int)
    try:
        return jsonify(D.list_bt_runs(status=status, type_=type_,
                                      page=page, page_size=page_size))
    except Exception as e:  # noqa: BLE001
        log.warning("回测列表失败: %s", e)
        return jsonify({"error": "query_failed", "message": str(e)}), 500


@bp.route("/api/backtest/runs/<int:run_id>")
@login_required
def api_bt_detail(run_id: int):
    row = D.get_bt_run(run_id)
    if not row:
        return jsonify({"error": "not_found", "message": f"回测 {run_id} 不存在"}), 404
    for key in ("params_json", "universe_json"):
        try:
            row[key.replace("_json", "")] = json.loads(row.get(key) or "{}")
        except (TypeError, ValueError):
            row[key.replace("_json", "")] = {}
    return jsonify(row)


@bp.route("/api/backtest/runs/<int:run_id>/equity")
@login_required
def api_bt_equity(run_id: int):
    if not D.get_bt_run(run_id):
        return jsonify({"error": "not_found"}), 404
    return jsonify({"run_id": run_id, "items": D.get_bt_equity(run_id)})


@bp.route("/api/backtest/runs/<int:run_id>/trades")
@login_required
def api_bt_trades(run_id: int):
    if not D.get_bt_run(run_id):
        return jsonify({"error": "not_found"}), 404
    page = request.args.get("page", 1, type=int)
    page_size = request.args.get("page_size", 50, type=int)
    return jsonify({"run_id": run_id, **D.get_bt_trades(run_id, page, page_size)})


@bp.route("/api/backtest/runs/<int:run_id>/per-stock")
@login_required
def api_bt_per_stock(run_id: int):
    if not D.get_bt_run(run_id):
        return jsonify({"error": "not_found"}), 404
    return jsonify({"run_id": run_id, "items": D.get_bt_per_stock(run_id)})


@bp.route("/api/backtest/runs/<int:run_id>", methods=["DELETE"])
@login_required
@csrf_required
def api_bt_delete(run_id: int):
    row = D.get_bt_run(run_id)
    if not row:
        return jsonify({"error": "not_found"}), 404
    if row["status"] == "running":
        # 执行中删行会让 worker 写结果时外键失败，只能显式拒绝
        return jsonify({"error": "running", "message": "任务执行中，无法删除"}), 409
    try:
        D.delete_bt_run(run_id)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": "delete_failed", "message": str(e)}), 500
    return jsonify({"ok": True, "id": run_id})


@bp.route("/api/backtest/compare", methods=["POST"])
@login_required
@csrf_required
def api_bt_compare():
    body = request.get_json(silent=True) or {}
    ids = body.get("run_ids") or []
    if not isinstance(ids, list):
        return _bad("run_ids 必须是数组")
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return _bad("run_ids 必须是整数数组")
    if not (2 <= len(ids) <= 5):
        return _bad("对比需要 2-5 组回测")
    result = D.bt_compare(ids)
    if result.get("error"):
        return jsonify(result), (404 if result["error"] == "not_found" else 400)
    return jsonify(result)


# ============================================================
# 任务可观测性（PRD §9.3）
# ============================================================

# 允许手动触发的一次性任务（白名单 → 固定 argv，绝不把前端字符串拼进命令行）
TASK_WHITELIST = {
    "run_pipeline": ["run_pipeline.py"],
    "sync_calendar": ["deploy/sync_calendar.py"],
    "sync_stock_master": ["deploy/sync_stock_master.py", "--markets", "A,HK"],
    "requeue_backtests": None,      # 特殊：直接调 DAO，不起子进程
}
TASK_COOLDOWN = 300                 # 手动触发限流：5 分钟（以 task_logs 落库时间判定）

# 手动触发项的展示元信息（前端按此渲染按钮，不在前端硬编码任务名）
# kind: subprocess=起子进程后台跑（202）；dao=直接调 DAO 同步返回（200）
TASK_META = {
    "run_pipeline": {"label": "分析流水线", "kind": "subprocess",
                     "note": "重跑当日三层分析与预测入库（休市会自动 skipped）"},
    "sync_calendar": {"label": "交易日历同步", "kind": "subprocess",
                      "note": "同步 A 股 / 港股交易日历"},
    "sync_stock_master": {"label": "股票主数据同步", "kind": "subprocess",
                          "note": "同步 A 股 / 港股全量代码表与热点标记"},
    "requeue_backtests": {"label": "回测重新排队", "kind": "dao",
                          "note": "把卡在 running 的回测任务重置为排队（worker 重启后自救）"},
}

# 定时/常驻任务名的中文标签（task_logs 里实际写入的名字）
TASK_LOG_LABELS = {
    "pipeline": "分析流水线（定时）",
    "worker_heartbeat": "回测 worker 心跳",
    "backtest_run": "回测执行",
    "sync_stock_master": "股票主数据同步（定时）",
    "sync_calendar": "交易日历同步（定时）",
    "manual_run_pipeline": "分析流水线（手动）",
    "manual_sync_calendar": "交易日历同步（手动）",
    "manual_sync_stock_master": "股票主数据同步（手动）",
}


@bp.route("/api/tasks")
@login_required
def api_tasks():
    """最近任务执行记录 + 回测队列概览（系统状态页与排查用）。"""
    limit = min(max(request.args.get("limit", 30, type=int), 1), 200)
    name = (request.args.get("task_name") or "").strip()
    logs = D.list_task_logs(name, limit)
    with D.get_conn() as conn:
        q = D._rows(D._exec(conn,
            "SELECT status, COUNT(*) AS n FROM bt_runs GROUP BY status"))
    queue = {r["status"]: int(r["n"]) for r in q}
    return jsonify({
        "logs": logs,
        "backtest_queue": queue,
        # 全部可手动触发的任务名（含 dao 类）。此前 `if v` 把 requeue_backtests
        # 过滤掉了，前端按 whitelist 渲染会漏掉这个按钮。
        "whitelist": sorted(TASK_WHITELIST),
        "tasks": [{"name": k, **TASK_META[k]} for k in sorted(TASK_WHITELIST)],
        "log_labels": TASK_LOG_LABELS,
        "cooldown_sec": TASK_COOLDOWN,
        # 距下次可触发的剩余秒数：**以库为准**，进程重启/多 worker 都不会丢
        "cooldown_left": _cooldown_left(),
    })


def _manual_log_name(name: str) -> str:
    return f"manual_{name}"


def _cooldown_left() -> Dict[str, int]:
    """各手动任务距下次可触发的剩余秒数（落库判定，见 db.seconds_since_last_task）。"""
    names = [_manual_log_name(k) for k in TASK_WHITELIST]
    ages = D.seconds_since_last_task(names, TASK_COOLDOWN)
    return {k: TASK_COOLDOWN - ages[_manual_log_name(k)]
            for k in TASK_WHITELIST if _manual_log_name(k) in ages}


@bp.route("/api/tasks/<name>/run", methods=["POST"])
@login_required
@csrf_required
def api_task_run(name: str):
    if name not in TASK_WHITELIST:
        return _bad(f"不支持的任务：{name}（可选 {', '.join(sorted(TASK_WHITELIST))}）")
    # 限流以 task_logs 落库时间为准：gunicorn --max-requests 10 会频繁重启 worker，
    # 纯内存字典每十来个请求就清零，等于限流形同虚设。
    left = _cooldown_left().get(name, 0)
    if left > 0:
        return jsonify({"ok": False, "throttled": True,
                        "message": f"请 {left}s 后再试"}), 429

    cmd = None if TASK_WHITELIST[name] is None else [sys.executable] + TASK_WHITELIST[name]
    # 先落 running 记录再执行：限流窗口从这一刻起算，dao 类同样留痕
    task_id = D.log_task_start(
        _manual_log_name(name),
        {"cmd": " ".join(cmd)} if cmd else {"mode": "dao"})

    if cmd is None:
        try:
            n = D.requeue_stale_bt_runs(0)
        except Exception as e:  # noqa: BLE001
            D.log_task_finish(task_id, "failed", str(e))
            raise
        D.log_task_finish(task_id, "succeeded", f"requeued={n}")
        return jsonify({"ok": True, "requeued": n, "task_id": task_id,
                        "message": f"已把 {n} 个卡住的任务重新排队"})

    def _run():
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=3600, cwd=os.getcwd())
            ok = proc.returncode == 0
            # 摘要首行给 exit code，便于列表页一眼判成败；正文保留输出尾部。
            # 失败时 stderr 优先（stdout 常常只有进度横幅，不含真因）。
            body = ((proc.stderr or "") if not ok else "") or (proc.stdout or "")
            if not ok and proc.stdout and proc.stderr:
                body = proc.stdout + "\n--- stderr ---\n" + proc.stderr
            D.log_task_finish(task_id, "succeeded" if ok else "failed",
                              f"exit={proc.returncode}\n{body[-1400:]}")
        except Exception as e:  # noqa: BLE001
            D.log_task_finish(task_id, "failed", str(e))

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"ok": True, "started": True, "task": name, "task_id": task_id,
                    "message": "任务已在后台启动，进度见 GET /api/tasks"}), 202


# ============================================================
# 兼容保留：同步接口（2.0 前端优先用 /api/backtest/runs）
# ============================================================

@bp.route("/api/backtest/pool")
@login_required
def api_backtest_pool():
    """全池预测跟随批量回测：等权组合 + 分方向前瞻 + 分标的（5min 内存缓存）"""
    # 默认 2023-01-01 起，防止全量回测 OOM（2G 机器扛不住 2020 至今全部数据）
    since = (request.args.get("since") or "").strip() or "2023-01-01"
    stop_loss = min(max(request.args.get("stop_loss", 0.0, type=float), 0.0), 50.0)
    weighted = request.args.get("weighted", "1") in ("1", "true", "yes")
    cache_key = f"{since}|{stop_loss}|{int(weighted)}"
    now = time.time()
    hit = _pool_cache.get(cache_key)
    if hit and now - hit[0] < 300:  # 5 分钟缓存，防止重复回测 OOM
        return jsonify(hit[1])
    keys, preds_map = B.load_pool_from_db(since)
    if not preds_map:
        return jsonify({"error": "no_predictions",
                        "message": "predictions 表暂无记录，先跑几期 pipeline"}), 404
    rep = B.pred_pool_report(keys, preds_map, since=since, stop_loss_pct=stop_loss,
                             include_weighted=weighted)
    if not rep["meta"]["n_stocks"]:
        return jsonify({"error": "no_data",
                        "message": "无可回测标的（对应 klines 历史不足，先跑 deploy/backfill_klines.py）"}), 404
    if len(_pool_cache) > 8:
        _pool_cache.clear()
    _pool_cache[cache_key] = (now, rep)
    return jsonify(rep)


@bp.route("/api/backtest/stock/<market>/<code>")
@login_required
def api_backtest_stock(market: str, code: str):
    """单标的策略回测（ma / rsi / pred）：绩效 + 交易明细 + 资金曲线"""
    if market not in ("SH", "SZ", "BJ", "HK") or not code.isalnum() or len(code) > 8:
        return jsonify({"error": "bad_request"}), 400
    strategy = (request.args.get("strategy") or "ma").lower()
    if strategy not in VALID_STRATEGIES:
        return jsonify({"error": "bad_request", "message": "strategy 需为 ma/rsi/pred"}), 400
    fast = min(max(request.args.get("fast", 5, type=int), 2), 250)
    slow = min(max(request.args.get("slow", 20, type=int), 3), 250)
    rsi_period = min(max(request.args.get("rsi_period", 14, type=int), 2), 100)
    rsi_low = min(max(request.args.get("rsi_low", 30.0, type=float), 1.0), 49.0)
    rsi_high = min(max(request.args.get("rsi_high", 70.0, type=float), 51.0), 99.0)
    stop_loss = min(max(request.args.get("stop_loss", 0.0, type=float), 0.0), 50.0)
    since = (request.args.get("since") or "").strip()

    D.init_db()
    klines = D.get_klines(code, market, start=since)
    if len(klines) < 30:
        return jsonify({"error": "no_data",
                        "message": f"klines 仅 {len(klines)} 根，先跑 deploy/backfill_klines.py 回补"}), 404

    if strategy == "ma":
        positions = B.ma_cross_positions(klines, fast, slow)
        label = f"ma_cross({fast},{slow})"
    elif strategy == "rsi":
        positions = B.rsi_positions(klines, rsi_period, rsi_low, rsi_high)
        label = f"rsi({rsi_period},{rsi_low:g},{rsi_high:g})"
    else:
        preds = D.get_predictions_for_backtest(code, market, start=since)
        if not preds:
            return jsonify({"error": "no_predictions",
                            "message": "该标的无预测记录，pred 策略无信号"}), 404
        positions = B.pred_positions(klines, preds)
        label = f"pred_follow({len(preds)} 条预测)"

    result = B.backtest(klines, positions, stop_loss_pct=stop_loss)
    return jsonify({"code": code, "market": market, "strategy": strategy,
                    "label": label, **result})
