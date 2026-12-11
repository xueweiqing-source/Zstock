"""回测执行器：把 `bt_runs` 的一行配置跑成结构化结果（不碰 DB 写操作）

职责边界：
- **本模块只算不写**：输入 `bt_runs` 行（dict），输出
  `{metrics, equity, trades, per_stock, meta}`。落库由 `db.save_bt_result` 负责，
  所以同一套逻辑能被 worker、CLI、验收脚本直接调用，不必启动队列。
- **单标的与全池共用一套指标口径**：两者都走 `backtest.backtest()` 的 stats，
  避免"单标的看一套数、全池看另一套数"这种对不上的老问题。
- **参数可复现（PRD §8.1.3）**：任务创建时冻结的 `indicator_snapshot_json`
  在执行期经 `analysis.rules_override` 注入 rule 阈值。内置策略（ma/rsi）的
  信号只依赖任务级 params 与指标口径（Cutler RSI 等，口径本身不可配），
  pred/pool 的持仓只依赖历史 predictions——因此快照保证的是"分析层规则可复现"，
  策略参数本就随任务落库，两者合起来任何历史回测都能重跑出一样的数。

两种任务的参数约定（都存在 `bt_runs.universe_json` 里）：

    single: {"code": "600519", "market": "SH"}
    pool:   {"mode": "all"}            # 全池（predictions 覆盖到的标的）

策略（`bt_runs.strategy`）：ma / rsi / pred；pool 模式固定 pred_follow。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any, Callable, Dict, List, Optional

import backtest as B
import db as D

log = logging.getLogger("backtest_runner")

MIN_BARS_SINGLE = 30        # 少于 30 根 K 线跑任何策略都没意义（MA20 都凑不满）
TRADING_DAYS = 250


def _safe(v: Any) -> Any:
    """指标值清洗：inf / nan 一律 None。

    `bt_metrics` 是横向对比的数据源，落 inf 会让 jsonify 输出非法 JSON
    （`Infinity`），浏览器 JSON.parse 直接抛错、整个对比页作废。
    """
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 4)


def _calmar(ann_return_pct: Optional[float], max_dd_pct: Optional[float]) -> Optional[float]:
    """Calmar = 年化收益 / |最大回撤|。回撤为 0 或无定义时给 None，不编数。"""
    if ann_return_pct is None or max_dd_pct is None or max_dd_pct == 0:
        return None
    return _safe(ann_return_pct / abs(max_dd_pct))


def coverage_warning(req_start: Any, req_end: Any,
                     data_range: Optional[Dict[str, Any]]) -> Optional[str]:
    """请求区间 vs 实际数据区间的偏差提示（P0-6）。

    `get_klines(start, end)` 只做过滤：库里没覆盖到的日期会被**静默丢弃**。
    2026-12-11 实测：请求 2025-01-01 起、实际从 2025-11-26 开始，界面毫无提示，
    用户会把"两个多月的回测"当成"近一年的回测"来解读 —— 这是结论级错误，不是显示问题。

    返回 None 表示请求区间完全落在数据覆盖内（或未指定区间，无从判定）。
    """
    if not data_range or not data_range.get("start"):
        return ("无法确认实际数据区间（该任务没有净值曲线：未成功，或所选区间内没有任何 K 线）")
    ds, de = str(data_range["start"]), str(data_range["end"])
    notes: List[str] = []
    rs = str(req_start or "")[:10]
    re_ = str(req_end or "")[:10]
    if rs and ds > rs:
        notes.append(f"所选起点 {rs} 早于库内最早的 K 线，实际自 {ds} 开始")
    if re_ and de < re_:
        notes.append(f"所选终点 {re_} 晚于库内最新的 K 线，实际至 {de} 结束")
    if not notes:
        return None
    tail = f"（实际 {data_range['bars']} 根 bar）" if data_range.get("bars") else ""
    return "数据覆盖不足：" + "；".join(notes) + tail


def _metrics_from_stats(stats: Dict[str, Any]) -> Dict[str, Any]:
    """把 `backtest._stats()` 的输出映射成 bt_metrics 的列。"""
    return {
        "total_return_pct": _safe(stats.get("total_return_pct")),
        "ann_return_pct": _safe(stats.get("ann_return_pct")),
        "max_drawdown_pct": _safe(stats.get("max_drawdown_pct")),
        "sharpe": _safe(stats.get("sharpe")),
        "calmar": _calmar(stats.get("ann_return_pct"), stats.get("max_drawdown_pct")),
        "buy_hold_pct": _safe(stats.get("buy_hold_pct")),
        "excess_pct": _safe(stats.get("excess_pct")),
        "n_trades": int(stats.get("n_trades") or 0),
        "n_open": int(stats.get("n_open") or 0),
        "win_rate_pct": _safe(stats.get("win_rate_pct")),
        "profit_factor": _safe(stats.get("profit_factor")),
        "avg_win_pct": _safe(stats.get("avg_win_pct")),
        "avg_loss_pct": _safe(stats.get("avg_loss_pct")),
    }


def _positions(strategy: str, klines: List[Dict], params: Dict[str, Any],
               code: str, market: str) -> tuple:
    """按策略生成持仓序列，返回 `(positions, label)`。"""
    if strategy == "ma":
        fast = int(params.get("fast", 5))
        slow = int(params.get("slow", 20))
        if not (2 <= fast <= 250 and 3 <= slow <= 250) or fast >= slow:
            raise ValueError(f"ma 参数非法：fast={fast} slow={slow}（要求 2<=fast<slow<=250）")
        return B.ma_cross_positions(klines, fast, slow), f"ma_cross({fast},{slow})"

    if strategy == "rsi":
        period = int(params.get("rsi_period", 14))
        low = float(params.get("rsi_low", 30.0))
        high = float(params.get("rsi_high", 70.0))
        if not (2 <= period <= 100) or not (1 <= low < high <= 99):
            raise ValueError(f"rsi 参数非法：period={period} low={low} high={high}")
        return B.rsi_positions(klines, period, low, high), \
            f"rsi({period},{low:g},{high:g})"

    if strategy == "pred":
        preds = D.get_predictions_for_backtest(code, market)
        if not preds:
            raise ValueError(f"{market}.{code} 无预测记录，pred 策略无信号")
        # 信号全落在最后一根 K 线上时永远等不到成交，回测只会给出"0 笔交易 0% 收益"
        # 这种假成功——宁可报错说清原因，也别让用户以为"跟预测操作不赚钱"
        if not B.tradable_signals(klines, preds):
            raise ValueError(
                f"{market}.{code} 的 {len(preds)} 条预测全部落在最后一根 K 线"
                f"（{klines[-1]['date']}）上，没有下一个交易日可成交；"
                "预测历史不足，先积累多期 pipeline 结果再回测")
        return B.pred_positions(klines, preds), f"pred_follow({len(preds)} 条预测)"

    raise ValueError(f"未知策略：{strategy}（可选 ma / rsi / pred）")


def _run_single(run: Dict[str, Any], universe: Dict[str, Any],
                params: Dict[str, Any],
                progress: Callable[[float], None]) -> Dict[str, Any]:
    code, market = universe.get("code"), universe.get("market")
    if not code or not market:
        raise ValueError("single 任务缺少 universe.code / universe.market")
    strategy = (run.get("strategy") or "ma").lower()

    progress(10)
    klines = D.get_klines(code, market, start=run.get("start_date") or "",
                          end=run.get("end_date") or "")
    if len(klines) < MIN_BARS_SINGLE:
        raise ValueError(
            f"{market}.{code} 仅 {len(klines)} 根 K 线（需 >= {MIN_BARS_SINGLE}），"
            "先跑 deploy/backfill_klines.py 回补历史")

    progress(35)
    positions, label = _positions(strategy, klines, params, code, market)

    progress(55)
    result = B.backtest(
        klines, positions,
        init_cash=float(run.get("init_cash") or 1_000_000),
        commission=float(run.get("commission") or 0.0003),
        stamp_tax=float(run.get("stamp_tax") or 0.0005),
        slippage_bps=float(run.get("slippage_bps") or 0.0),
        stop_loss_pct=float(run.get("stop_loss_pct") or 0.0),
    )

    # 基准曲线：同一区间买入持有（用后复权收盘价，与策略同口径）
    init_cash = float(run.get("init_cash") or 1_000_000)
    c0 = klines[0]["close"]
    eq = [{
        "date": d, "equity": round(v, 2),
        "bench_equity": round(init_cash * (c / c0), 2) if c0 else None,
    } for (d, v), c in zip(result["equity_curve"], [k["close"] for k in klines])]

    trades = [{
        "code": code, "market": market,
        "entry_date": t.get("entry_date"), "entry_price": t.get("entry_price"),
        "exit_date": t.get("exit_date"), "exit_price": t.get("exit_price"),
        "shares": t.get("shares"), "ret_pct": t.get("ret_pct"),
        "reason": t.get("reason") or ("持仓中" if t.get("open") else "信号"),
    } for t in result["trades"]]

    progress(90)
    snap = _indicator_snapshot(run)
    data_range = {"start": str(klines[0]["date"]), "end": str(klines[-1]["date"]),
                  "bars": len(klines)}
    return {
        "metrics": _metrics_from_stats(result["stats"]),
        "equity": eq,
        "trades": trades,
        "per_stock": [],
        "meta": {"label": label, **result["meta"], "bars": len(klines),
                 "data_range": data_range,
                 "coverage_warning": coverage_warning(run.get("start_date"),
                                                     run.get("end_date"), data_range),
                 "indicator_versions": snap.get("versions")},
    }


def _run_pool(run: Dict[str, Any], universe: Dict[str, Any],
              params: Dict[str, Any],
              progress: Callable[[float], None]) -> Dict[str, Any]:
    """全池预测跟随（sleeve 等权组合 + 分标的）。"""
    since = run.get("start_date") or "2023-01-01"
    progress(8)
    keys, preds_map = B.load_pool_from_db(since)
    if not preds_map:
        raise ValueError(f"{since} 之后 predictions 表无记录，先跑几期 pipeline")

    def _cb(done: int, total: int) -> None:
        # 数据准备占 10%，逐标的推进占 10-85%
        progress(10 + (done / max(total, 1)) * 75)

    rep = B.pred_pool_report(
        keys, preds_map, since=since,
        init_cash=float(run.get("init_cash") or 1_000_000),
        commission=float(run.get("commission") or 0.0003),
        stamp_tax=float(run.get("stamp_tax") or 0.0005),
        slippage_bps=float(run.get("slippage_bps") or 0.0),
        stop_loss_pct=float(run.get("stop_loss_pct") or 0.0),
        include_weighted=bool(params.get("weighted", True)),
        progress_cb=_cb,
    )
    meta = rep["meta"]
    if not meta.get("n_candidates"):
        raise ValueError("无可回测标的（K 线不足，先跑 deploy/backfill_klines.py）")
    if not meta.get("n_stocks"):
        # 库里只积累了一天的预测（上线首日）时，所有信号都堆在最后一根 K 线上，
        # 一次成交都不会发生。此时组合曲线是一条水平线，指标全是 0——
        # 报成"成功"就等于告诉用户"跟预测操作收益 0%"，这是错的结论。
        end = meta.get("end") or "最后一根 K 线"
        raise ValueError(
            f"全池 {meta['n_candidates']} 只标的的预测全部落在最后一根 K 线（{end}）上，"
            "没有任何一条信号有后续交易日可成交，回测无法得出有效结论；"
            "先积累多期 pipeline 预测历史（至少 T+1 已收盘）再跑")

    portfolio = rep["portfolio"]
    bench = dict(portfolio.get("bench_curve") or [])
    eq = [{"date": d, "equity": round(v, 2), "bench_equity": round(bench[d], 2) if d in bench else None}
          for d, v in portfolio["equity_curve"]]

    progress(90)
    metrics = _metrics_from_stats(portfolio["stats"])
    # 组合层没有统一交易簿（`_curve_stats` 不产出 n_trades），但各只 sleeve 的
    # 真实成交笔数是可汇总的。留 0 会让横向对比显示"这个策略一笔没做"——
    # 那是谎报。胜率/盈亏比在组合层无定义，保持 None 不编造。
    metrics["n_trades"] = sum(int(s.get("n_trades") or 0) for s in rep["per_stock"])
    # P0-6：全池的实际区间取组合曲线首末日（`meta.start/end` 是预测覆盖区间，
    # 不等于 K 线覆盖区间——两者都必须说清，用户看的是"实际跑了多久"）
    data_range = {"start": str(meta["start"]), "end": str(meta["end"]), "bars": None}
    excluded = int(meta.get("n_candidates") or 0) - int(meta.get("n_stocks") or 0)
    return {
        "metrics": metrics,
        "equity": eq,
        "trades": [],      # 全池模式的明细在 per_stock，不重复存交易级
        "per_stock": rep["per_stock"],
        "meta": {
            "label": f"pred_pool({meta['n_stocks']} 只有效/{meta['n_candidates']} 只候选)",
            "n_stocks": meta["n_stocks"],
            "n_candidates": meta["n_candidates"],
            "n_excluded": max(excluded, 0),
            "n_preds": meta["n_preds"],
            "direction_stats": rep.get("direction_stats") or {},
            "start": meta["start"], "end": meta["end"],
            "data_range": data_range,
            "coverage_warning": coverage_warning(run.get("start_date") or since,
                                                 run.get("end_date"), data_range),
            "weighted": (rep.get("weighted") or {}).get("stats") if rep.get("weighted") else None,
            "indicator_versions": _indicator_snapshot(run).get("versions"),
        },
    }


def _indicator_snapshot(run: Dict[str, Any]) -> Dict[str, Any]:
    """取任务创建时冻结的指标快照（PRD §8.1.3）。无快照（历史任务）返回 {}。"""
    raw = run.get("indicator_snapshot_json")
    if isinstance(raw, dict):
        return raw
    try:
        snap = json.loads(raw or "{}")
        return snap if isinstance(snap, dict) else {}
    except (TypeError, ValueError):
        return {}


def execute(run: Dict[str, Any],
            progress: Optional[Callable[[float], None]] = None) -> Dict[str, Any]:
    """执行一个回测任务。`run` 是 `bt_runs` 的一行（dict）。

    失败一律抛异常，由调用方（worker）捕获后写 `bt_runs.error`——
    这里**不吞异常**，否则界面上只会看到"失败"两个字，没法定位。

    可复现（PRD §8.1.3）：任务带 `indicator_snapshot_json` 时，rule 阈值经
    `analysis.rules_override` 注入、technical 参数显式传给指标计算——
    整段执行用创建时冻结的参数，后续改参/回滚不影响重跑结果。
    """
    import analysis as A

    cb = progress or (lambda pct: None)
    try:
        params = json.loads(run.get("params_json") or "{}")
    except (TypeError, ValueError):
        params = {}
    try:
        universe = json.loads(run.get("universe_json") or "{}")
    except (TypeError, ValueError):
        universe = {}

    snap = _indicator_snapshot(run)
    rule_params = snap.get("rule") if isinstance(snap.get("rule"), dict) else None

    run_type = (run.get("type") or "single").lower()
    with A.rules_override(rule_params):
        if run_type in ("single", "stock"):
            return _run_single(run, universe, params, cb)
        if run_type in ("pool", "portfolio"):
            return _run_pool(run, universe, params, cb)
        raise ValueError(f"未知回测类型：{run_type}（可选 single / pool）")
