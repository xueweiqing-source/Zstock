"""预测对账结算（PRD §8.2.1 预测对账；2.0 整改 P0-3）

**为什么单独成模块**：结算原先只是 `run_pipeline.run()` 里的一个步骤，且候选集用
`run_id < 当前期` 卡定 —— pipeline 不跑就永远没人结算。2026-12-11 真实环境实测：
`predictions` 表 1645 条 **100% `hit IS NULL`**，报告池命中率恒为「未对账」，
而命中率正是这个平台的核心价值指标。现在结算独立成任务，由 worker 内置调度
每日 15:10（A股/港股收盘后）执行，pipeline 末尾仍复用同一份实现。

**三条不可动摇的口径**（与 P0-1 交易日守卫一脉相承）：

1. 目标日**当天且已收盘** → 用实时快照结算（`session.can_settle` 把关）。
2. 目标日**已过期** → 用库内日线（`klines`）按「目标日收盘 / 目标日前一交易日收盘」算
   涨跌幅，**前提是前一交易日必须等于预测生成日**（否则说明预测价不是那一天收盘口径，
   宁可不算）。用比值而不是跨口径相除：klines 是后复权、`price_at_pred` 是不复权实时价，
   两者绝对值不可比，但同一序列内相邻两日比值不受复权因子影响。
   —— 这一条是 2026-12-11 补的：原先"过期一律不结算"会让漏跑几天的预测**永久**卡死
   （实测 1645 条全部未对账），命中率永远为 0 样本，等于核心指标不可用。
3. `target_date` 为空的历史行（1.x 遗留）保留旧行为（用当前价结算），但**单独计数
   并告警**，不与正常结算混在一起。

只写 `result_pct / hit / result_date` 三个字段，绝不改写方向、评分等预测内容；
重复执行幂等（候选集永远是 `result_pct IS NULL`）。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional

import config as C
import db as D
from services import providers as S
from services import session as SS

log = logging.getLogger("settle")

DEFAULT_LIMIT = 5000      # 单轮结算上限，避免一次拉起几万条（可重复执行，慢慢消化）


def _kline_settle_pct(p: Dict[str, Any], cache: Dict[tuple, Dict[str, float]]):
    """过期目标日：用库内日线算涨跌幅。返回 (pct, prev_date) 或 (None, 原因)。

    口径前提（强校验，不满足就不算）：
    - `klines` 里要有目标日那一根，以及它之前至少一根；
    - 目标日的**前一交易日**必须等于预测生成日 —— 预测价 `price_at_pred` 是生成时点
      的实时价，22:00 跑批时就是当日收盘价。若两者对不上（例如周末补跑、或生成日与
      前一交易日不同），说明"预测价 → 目标日"不是相邻两日的口径，不能拿比值充数。
    """
    td = str(p.get("target_date") or "")[:10]
    code, market = p.get("code"), p.get("market")
    key = (code, market)
    if key not in cache:
        try:
            rows = D.get_klines(code, market, end=td, limit=30)
        except Exception as e:  # noqa: BLE001
            log.warning("结算取日线失败 %s.%s: %s", market, code, e)
            rows = []
        cache[key] = {str(r["date"])[:10]: r.get("close") for r in rows if r.get("close")}
    closes = cache[key]
    if td not in closes:
        return None, "目标日无日线（klines 未覆盖）"
    prev = [d for d in closes if d < td]
    if not prev:
        return None, "目标日之前无日线"
    prev_d = max(prev)
    created = str(p.get("created_at") or "")[:10]
    if created and created != prev_d:
        return None, f"前一交易日({prev_d})≠预测生成日({created})"
    c_td, c_prev = closes[td], closes[prev_d]
    if not c_prev:
        return None, "前一交易日收盘价缺失"
    return (c_td / c_prev - 1.0) * 100.0, prev_d


def run_settle(now: Optional[datetime] = None, dry_run: bool = False,
               limit: int = DEFAULT_LIMIT) -> Dict[str, Any]:
    """执行一轮对账结算。

    返回 {pending, checked, filled, skipped, skip_reasons, dry_run, legacy}
    - pending  ：库里待结算条数（含本轮未纳入的）
    - checked  ：本轮真正取价结算的条数
    - filled   ：成功写入 hit 的条数（取不到行情的会留在 checked 却未 filled）
    - legacy   ：其中 target_date 为空的历史行条数（已结算但口径不同，需知情）
    """
    now = now or C.now_bj()
    rules = C.load_rules()
    flat_pct = float(rules.get("backtest_flat_pct", 1.0))

    pending_rows = D.list_unsettled_predictions(limit=limit)
    if not pending_rows:
        log.info("结算：无待对账预测")
        return {"pending": 0, "checked": 0, "filled": 0, "skipped": 0,
                "skip_reasons": {}, "dry_run": dry_run, "legacy": 0}

    live, kline_rows, skipped = [], [], {}
    legacy = 0
    kline_cache: Dict[tuple, Dict[str, float]] = {}
    today_str = now.strftime("%Y-%m-%d")

    for p in pending_rows:
        if not p.get("price_at_pred"):
            continue                     # 没有预测时点价格，涨跌无从计算 → 跳过不猜
        td = str(p.get("target_date") or "")[:10]
        if not td:
            # 1.x 遗留：无目标日，无法判断是否已收盘 → 沿用旧行为（当前价结算）但要告警
            live.append(p)
            legacy += 1
            skipped.setdefault("legacy_no_target_date", []).append(p["code"])
            continue
        try:
            sm = SS.session_market(p["market"])
        except ValueError:
            skipped.setdefault("unknown_market", []).append(f'{p["market"]}.{p["code"]}')
            continue
        ok, why = SS.can_settle(sm, td, now=now)
        if ok:
            live.append(p)
            continue
        if td < today_str:
            # 目标日已过期：先用库内日线补（口径前提见 _kline_settle_pct），补不了才放弃
            pct, info = _kline_settle_pct(p, kline_cache)
            if pct is None:
                skipped.setdefault(f"过期且日线补不了：{info}", []).append(
                    f'{p["market"]}.{p["code"]}@{td}')
            else:
                kline_rows.append((p, pct, td))
        else:
            skipped.setdefault(why, []).append(f'{p["market"]}.{p["code"]}@{td}')

    for why, items in skipped.items():
        log.warning("结算：跳过 %d 条（%s）%s", len(items), why,
                    f" 例：{items[:3]}" if items else "")

    if not live and not kline_rows:
        log.info("结算：待对账 %d 条，全部不满足结算条件", len(pending_rows))
        return {"pending": len(pending_rows), "checked": 0, "filled": 0,
                "skipped": sum(len(v) for v in skipped.values()),
                "skip_reasons": {k: len(v) for k, v in skipped.items()},
                "dry_run": dry_run, "legacy": legacy, "kline_filled": 0}

    if dry_run:
        log.info("结算[DRY-RUN]：待对账 %d 条，实时价可结算 %d 条 / 日线补结算 %d 条"
                 "（含历史无目标日 %d 条）",
                 len(pending_rows), len(live), len(kline_rows), legacy)
        return {"pending": len(pending_rows),
                "checked": len(live) + len(kline_rows), "filled": 0,
                "skipped": sum(len(v) for v in skipped.values()),
                "skip_reasons": {k: len(v) for k, v in skipped.items()},
                "dry_run": True, "legacy": legacy, "kline_filled": len(kline_rows)}

    log.info("结算：待对账 %d 条 → 实时价 %d 条 / 日线补 %d 条（震荡阈值 %.1f%%，含历史无目标日 %d 条）",
             len(pending_rows), len(live), len(kline_rows), flat_pct, legacy)

    def _judge(direction: Optional[str], pct: float) -> int:
        if direction == "看涨":
            return 1 if pct > 0 else 0
        if direction == "看跌":
            return 1 if pct < 0 else 0
        return 1 if abs(pct) < flat_pct else 0

    filled = 0
    kline_filled = 0

    # ---- A. 过期目标日：日线补结算（result_date 记目标日本身，口径可自证）----
    for p, pct, td in kline_rows:
        try:
            D.record_result(p["id"], round(pct, 2), _judge(p.get("direction"), pct), td)
            filled += 1
            kline_filled += 1
        except Exception as e:  # noqa: BLE001
            log.warning("日线结算写库失败 id=%s: %s", p.get("id"), e)

    # ---- B. 目标日已收盘 / 1.x 遗留：实时快照结算 ----
    no_quote = 0
    if live:
        pairs = [(p["market"], p["code"]) for p in live]
        live_quotes = S.fetch_quotes_batch(pairs)   # 一次性批量取价（腾讯 50 只/批）
        for p in live:
            q = live_quotes.get(p["code"])
            if not q or q.get("price") is None:
                no_quote += 1
                continue
            pct = (q["price"] / p["price_at_pred"] - 1.0) * 100.0
            D.record_result(p["id"], round(pct, 2),
                            _judge(p.get("direction"), pct), today_str)
            filled += 1

    if no_quote:
        log.warning("结算：%d 条取不到行情（源失败或停牌），保留待下次结算", no_quote)
    log.info("结算完成：写库 %d 条（其中日线补 %d 条）", filled, kline_filled)
    return {"pending": len(pending_rows), "checked": len(live) + len(kline_rows),
            "filled": filled, "kline_filled": kline_filled, "no_quote": no_quote,
            "skipped": sum(len(v) for v in skipped.values()),
            "skip_reasons": {k: len(v) for k, v in skipped.items()},
            "dry_run": False, "legacy": legacy}


def main() -> int:
    """独立执行入口：python -m services.settle [--dry-run]"""
    import sys
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    dry = "--dry-run" in sys.argv
    task_id = None
    try:
        D.init_db()
        task_id = D.log_task_start("settle", {"dry_run": dry})
    except Exception as e:  # noqa: BLE001  任务日志失败不能阻塞结算
        log.warning("任务日志写入失败：%s", e)
    try:
        r = run_settle(dry_run=dry)
        msg = (f"待对账 {r['pending']} / 本轮 {r['checked']} / 写库 {r['filled']}"
               f"（日线补 {r.get('kline_filled', 0)}） / 跳过 {r['skipped']}"
               + ("（DRY-RUN 未写库）" if dry else ""))
        log.info(msg)
        if task_id:
            D.log_task_finish(task_id, "succeeded", msg)
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("结算失败")
        if task_id:
            D.log_task_finish(task_id, "failed", f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
