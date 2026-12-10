"""定时任务主入口：抓取 → 分析 → 落库 → 回测 → 生成报告

cron 调用：每日 22:00 执行（Asia/Shanghai），预测次一交易日。
消息面窗口 = 当日 00:00 至执行时点。

P0-1 交易日守卫（2026-12-08）：
- 非交易日**不抓取、不产出预测**，只写一条 `runs`（is_trading_day=0 + skipped_reason），
  避免周末/节假日用陈旧行情产出"僵尸预测"污染命中率。
- 每只预测按**其所在市场的次一交易日**填 `target_date`（A股与港股日历不同），
  绝不用"自然日 +1"兜底；日历无数据时降级为工作日并标注未校验。
- 回测对账只结算**目标日已收盘**的预测；目标日未到 / 已过期的一律不结算（宁可不算，不用错价格）。
- 手工强制运行：`--force` 或 `SF_FORCE_RUN=1`（run_type=manual）。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timedelta
from typing import Any, Dict

import config as C
from services import providers as S
from services import jsonutil as JU  # P0-4：非有限浮点清洗，避免落盘/入库非法 JSON
from services import session as SS    # P0-1：交易日守卫 / 目标交易日 / 结算守卫
import analysis as A
import report_gen as R
import db as D
import llm as L

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("pipeline")

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
MARKET_LABEL = {"A": "A股", "HK": "港股"}

_LAST_TASK_ID: int | None = None  # 供 __main__ 异常时补记 failed


def force_run() -> bool:
    """手工强制运行（忽略交易日守卫）。"""
    return "--force" in sys.argv or os.environ.get("SF_FORCE_RUN") == "1"


def trading_day_guard(now: datetime) -> Dict[str, Any]:
    """判断今天是否需要跑 pipeline。

    返回 {run, open_markets, closed_markets, verified, reason}。
    A 股与港股任一开市即跑；两者都休市则整轮跳过。
    日历无数据时按工作日降级，`verified=False`（调用方必须提示"节假日未校验"）。
    """
    open_markets, closed_markets = [], []
    verified = True
    for m in ("A", "HK"):
        is_open, ok = SS.is_open_day(m, now=now)
        verified = verified and ok
        (open_markets if is_open else closed_markets).append(m)

    if open_markets:
        reason = ""
    else:
        labels = "/".join(MARKET_LABEL[m] for m in closed_markets)
        reason = f"{labels}今日均休市（周末或节假日）"
    if not verified:
        log.warning("交易日历无数据：按工作日降级判断，节假日未校验（补齐 market_calendar 后自动生效）")
    return {
        "run": bool(open_markets),
        "open_markets": open_markets,
        "closed_markets": closed_markets,
        "verified": verified,
        "reason": reason,
    }


def save_skipped_run(run_id: str, now: datetime, guard: Dict[str, Any]) -> Dict[str, Any]:
    """非交易日：只落一条 runs 记录（不抓取、不产出预测、不生成报告）。"""
    reason = guard["reason"] + ("" if guard["verified"] else "；交易日历未校验")
    result = {
        "meta": {
            "run_id": run_id,
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "report_date": now.strftime("%Y-%m-%d"),
            "run_weekday": WEEKDAYS[now.weekday()],
            "news_window": "—（非交易日，未采集）",
            "is_trading_day": 0,
            "skipped_reason": reason,
            "run_type": "scheduled",
        },
        # 非交易日没跑研判：engine 留空（未研判），不假标 rule
        "pool": {}, "market_forecast": {"engine_note": "非交易日未研判"}, "stocks": [],
        "news": {}, "news_list": [], "sources": [], "gaps": [],
    }
    D.save_run(result)
    log.info("==== 非交易日，跳过本轮（%s）====", reason)
    return {"skipped": True, "reason": reason, "run_id": run_id, "stocks": 0}


def news_window_hours() -> tuple:
    """每日运行：采集当日 00:00 至执行时点的消息面"""
    now = C.now_bj()
    hours = (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() / 3600
    return max(hours, 1.0), f"{now.strftime('%Y-%m-%d')} 当日消息（00:00 至执行时点）"


def run_backtest(run_id: str, now: datetime | None = None) -> dict:
    """对往期预测回填实际涨跌与命中。

    P0-1 结算守卫：只结算**目标日已收盘**的预测。
    - target_date 为空（1.x 历史数据）→ 保留旧行为（用当前价结算），单独计数并告警
    - 目标日未到 / 已过期 / 目标日尚未收盘 → 不结算，计入 skipped（宁可不算，不用错价格充数）
    """
    rules = C.load_rules()
    flat_pct = float(rules.get("backtest_flat_pct", 1.0))
    pending = D.list_unverified_predictions(run_id)
    if not pending:
        return {"checked": 0, "filled": 0, "skipped": 0}

    settleable, skipped = [], {}
    for p in pending:
        if not p.get("price_at_pred"):
            continue
        td = p.get("target_date")
        if not td:
            # 1.x 遗留：无 target_date，无法判断目标日是否已收盘
            settleable.append(p)
            skipped.setdefault("legacy_no_target_date", []).append(p["code"])
            continue
        try:
            sm = SS.session_market(p["market"])
        except ValueError:
            skipped.setdefault("unknown_market", []).append(f'{p["market"]}.{p["code"]}')
            continue
        ok, why = SS.can_settle(sm, str(td), now=now)
        if ok:
            settleable.append(p)
        else:
            skipped.setdefault(why, []).append(f'{p["market"]}.{p["code"]}@{td}')

    for why, items in skipped.items():
        log.warning("回测：跳过 %d 条（%s）%s", len(items), why,
                    f" 例：{items[:3]}" if items else "")

    if not settleable:
        log.info("回测：无满足结算条件的预测（待对账 %d 条全部跳过）", len(pending))
        return {"checked": 0, "filled": 0, "skipped": sum(len(v) for v in skipped.values()),
                "skip_reasons": {k: len(v) for k, v in skipped.items()}}

    log.info("回测：待对账 %d 条，可结算 %d 条（震荡阈值 %.1f%%）",
             len(pending), len(settleable), flat_pct)

    need = [(p["market"], p["code"], p["id"], p["direction"], p["price_at_pred"])
            for p in settleable]
    pairs = [(m, c) for m, c, *_ in need]
    live_quotes = S.fetch_quotes_batch(pairs)

    filled = 0
    today = (now or C.now_bj()).strftime("%Y-%m-%d")
    for market, code, pid, direction, pred_price in need:
        q = live_quotes.get(code)
        if not q or q.get("price") is None or not pred_price:
            continue
        cur = q["price"]
        pct = (cur / pred_price - 1.0) * 100.0
        if direction == "看涨":
            hit = 1 if pct > 0 else 0
        elif direction == "看跌":
            hit = 1 if pct < 0 else 0
        else:
            hit = 1 if abs(pct) < flat_pct else 0
        D.record_result(pid, round(pct, 2), hit, today)
        filled += 1
    log.info("回测：对账完成 %d/%d", filled, len(need))
    return {"checked": len(need), "filled": filled,
            "skipped": sum(len(v) for v in skipped.values()),
            "skip_reasons": {k: len(v) for k, v in skipped.items()}}


def run() -> dict:
    t0 = time.time()
    now = C.now_bj()
    run_id = now.strftime("%Y%m%d_%H%M%S")
    D.init_db()
    log.info("==== pipeline 启动 %s ====", run_id)

    task_id = None
    global _LAST_TASK_ID
    try:
        task_id = D.log_task_start("pipeline", {"run_id": run_id, "force": force_run()})
        _LAST_TASK_ID = task_id
    except Exception as e:  # noqa: BLE001  任务日志失败不能阻塞主流程
        log.warning("任务日志写入失败：%s", e)

    # ---------- 0. 交易日守卫（P0-1）----------
    guard = trading_day_guard(now)
    forced = force_run()
    if not guard["run"] and not forced:
        summary = save_skipped_run(run_id, now, guard)
        if task_id:
            D.log_task_finish(task_id, "skipped", guard["reason"])
        return summary
    if forced and not guard["run"]:
        log.warning("强制运行（--force / SF_FORCE_RUN=1）：%s，仍按非交易日处理目标日", guard["reason"])

    # 各市场的预测目标日 = 今日之后的最近交易日（A股与港股日历不同）
    target_dates: Dict[str, str] = {}
    target_verified = True
    for m in ("A", "HK"):
        td, ok = SS.next_trading_day_after(m, now=now)
        target_dates[m] = td.isoformat()
        target_verified = target_verified and ok
        if not ok:
            log.warning("%s 目标交易日未校验（按工作日降级）：%s", MARKET_LABEL[m], td)
    log.info("预测目标交易日：A股 %s / 港股 %s%s", target_dates["A"], target_dates["HK"],
             "" if target_verified else "（日历未校验）")

    # ---------- 1. 热股池 ----------
    log.info("步骤 1/7 抓取热点股票池 …")
    pool = S.build_stock_pool()
    stocks = pool["pool"]
    log.info("股票池合并完成：A股 %d 只，港股 %d 只，合计 %d",
             pool["stats"]["merged_a"], pool["stats"]["merged_hk"], pool["stats"]["total"])

    # P0-1：休市市场的标的用陈旧行情分析没有意义 → 不产出预测
    if not forced and guard["closed_markets"]:
        kept, dropped = [], {}
        for item in stocks:
            try:
                sm = SS.session_market(item["market"])
            except ValueError:
                sm = "A"
            if sm in guard["open_markets"]:
                kept.append(item)
            else:
                dropped[sm] = dropped.get(sm, 0) + 1
        stocks = kept
        for m, n in dropped.items():
            log.warning("%s今日休市：跳过 %d 只（不产出预测）", MARKET_LABEL.get(m, m), n)
        if not stocks:
            summary = save_skipped_run(run_id, now, guard)
            if task_id:
                D.log_task_finish(task_id, "skipped", "池内标的所属市场今日均休市")
            return summary

    # ---------- 2. 批量行情 ----------
    log.info("步骤 2/7 抓取批量行情 …")
    pairs = [(s["market"], s["code"]) for s in stocks]
    quotes = S.fetch_quotes_batch(pairs)
    log.info("行情获取 %d/%d", len(quotes), len(pairs))

    # ---------- 3. 逐只 K 线 + 财务 ----------
    log.info("步骤 3/7 抓取 K 线与财务（逐只，礼貌限速） …")
    stock_results = []
    for i, item in enumerate(stocks, 1):
        code, mkt = item["code"], item["market"]
        quote = quotes.get(code)
        try:
            klines = S.fetch_kline(mkt, code, C.KLINE_DAYS)
        except Exception as e:  # noqa: BLE001
            log.warning("K线失败 %s.%s: %s", mkt, code, e)
            klines = []
        # 量化底座：后复权日线落库（历史值不随除权变动，逐日积累供回测）。
        # **必须核对实际口径**：fqkline 不可用时 provider 会降级成不复权，
        # 把不复权数据标成 hfq 落进回测底座是最坏的情况（口径污染，事后无法辨别），
        # 所以降级数据一律不落库，只在当期分析里用。
        try:
            res_hfq = S.fetch_kline_ex(mkt, code, C.KLINE_DAYS, fq="hfq")
            if res_hfq["rows"] and res_hfq["fq"] == "hfq":
                D.upsert_klines(code, mkt, res_hfq["rows"], fq_type="hfq")
            elif res_hfq["rows"]:
                log.warning("%s.%s 后复权不可用（实际口径=%s），跳过落库以免污染回测底座",
                            mkt, code, res_hfq["fq"] or "不复权")
        except Exception as e:  # noqa: BLE001
            log.warning("K线落库失败 %s.%s: %s", mkt, code, e)
        try:
            fund = S.fetch_fundamentals(mkt, code)
        except Exception as e:  # noqa: BLE001
            log.warning("财务失败 %s.%s: %s", mkt, code, e)
            fund = {}
        try:
            res = A.analyze_stock(item, quote or {}, klines, fund)
            stock_results.append(res)
        except Exception as e:  # noqa: BLE001
            log.warning("分析失败 %s.%s: %s", mkt, code, e)
        if i % 25 == 0:
            log.info("  … 已处理 %d/%d", i, len(stocks))
    log.info("个股分析完成 %d 只", len(stock_results))

    # P0-1：每只预测按**其所在市场**填目标交易日（A股与港股日历不同）
    for s in stock_results:
        try:
            sm = SS.session_market(s["market"])
        except ValueError:
            sm = "A"
        s["target_date"] = target_dates.get(sm) or target_dates["A"]

    # ---------- 4. 消息面 ----------
    log.info("步骤 4/7 抓取消息面 …")
    hours, window_desc = news_window_hours()
    news = S.fetch_news(hours_back=hours, page_size=100)
    sent = A.score_sentiment(news)
    log.info("消息 %d 条，情绪分 %s（%s）", len(news), sent["score"], sent["label"])

    # ---------- 5. 大盘预测（量化层 → LLM 研判可选增强） ----------
    log.info("步骤 5/7 大盘预测 …")
    index_data = S.fetch_indices()
    index_klines = {}
    for name, (secid, mkt_prefix) in S.INDEX_SECMAP.items():
        code = secid.split(".")[1]
        mkt = "SH" if mkt_prefix == "SH" else "SZ"
        # 指数必须走 fetch_index_kline（kline/kline 接口）：fetch_kline 是
        # 个股复权接口，对指数静默返回空列表，会让趋势/MA 判断整块缺失。
        index_klines[name] = S.fetch_index_kline(mkt, code, 120)
    market_fc = A.forecast_market(index_data, index_klines, index_data.get("breadth") or {}, sent)

    market_fc["engine"] = "rule"
    market_fc["llm_used"] = False
    market_fc["engine_note"] = ""
    if L.llm_enabled():
        log.info("  LLM 研判引擎：%s", L._model())
        md_lines = []
        for r in market_fc.get("index_rows") or []:
            md_lines.append(
                f"- {r['name']}: 现价{r['price']}, 5日{r['chg_5d']}%, 20日{r['chg_20d']}%, "
                f"MA20{'站上' if r['above20'] else '跌破'}, MA60{'站上' if r['above60'] else '跌破'}"
            )
        br = market_fc.get("breadth") or {}
        md_lines.append(
            f"- 市场广度: 上涨{br.get('up')} / 下跌{br.get('down')} / 平盘{br.get('flat')}"
            f"（占比{br.get('up_ratio')}%）"
        )
        llm_mkt = L.market_narrative(
            "\n".join(md_lines),
            f"情绪分{sent['score']}（{sent['label']}），样本{sent['count']}条；"
            f"利好关键词{[h['word'] for h in sent.get('pos_hits', [])]}；"
            f"利空关键词{[h['word'] for h in sent.get('neg_hits', [])]}",
            f"量化层结论：{market_fc.get('trend')}（综合分{market_fc.get('composite_score')}）；"
            f"依据：{'; '.join(market_fc.get('factors', [])[:3])}",
        )
        if llm_mkt:
            market_fc = {
                **market_fc,
                "trend": llm_mkt["trend"],
                "stance": llm_mkt.get("summary") or market_fc.get("stance"),
                "factors": llm_mkt.get("factors") or market_fc.get("factors"),
                "risks": llm_mkt.get("risks") or market_fc.get("risks"),
                "key_watch": llm_mkt.get("key_watch") or [],
                "confidence": llm_mkt.get("confidence"),
                "engine": llm_mkt.get("engine"),
                "llm_used": True,
            }
            market_fc["engine_note"] = ""
            log.info("  LLM 研判完成：%s（置信度 %s）", llm_mkt["trend"], llm_mkt["confidence"])
        else:
            # 降级原因取 llm.py 的实测记录，区分「调用失败」与「输出不合规」
            reason = L.last_error() or "LLM 无有效输出"
            market_fc["engine_note"] = f"LLM 已启用但降级：{reason}"[:255]
            log.info("  LLM 研判失败/无输出，保留规则结论（%s）", reason)
    else:
        market_fc["engine_note"] = "LLM 未配置或未启用，使用确定性规则叙事"
        log.info("  LLM 未配置（LLM_API_BASE/LLM_API_KEY），使用规则叙事")

    # ---------- 6. 回测对账 ----------
    log.info("步骤 6/7 回测对账往期预测 …")
    bt = run_backtest(run_id, now=now)
    market_fc["backtest"] = bt

    # ---------- 7. 生成报告 + 落库 ----------
    log.info("步骤 7/7 生成 HTML 报告并落库 …")
    fetched_at = pool.get("fetched_at") or now.strftime("%Y-%m-%d %H:%M:%S")
    sources = [
        {"item": "热点 A 股池", "source": f'{C.SRC_EASTMONEY} / {C.SRC_THS}',
         "detail": "人气榜 + 热股榜，代码级去重合并", "fetched_at": fetched_at},
        {"item": "热点港股池", "source": C.SRC_EASTMONEY,
         "detail": "成交额榜 TOP100 + 涨幅榜 TOP50（热度代理口径）", "fetched_at": fetched_at},
        {"item": "个股行情/PE/PB", "source": C.SRC_TENCENT,
         "detail": "qt.gtimg.cn 批量快照", "fetched_at": fetched_at},
        {"item": "个股日线", "source": C.SRC_TENCENT,
         "detail": "web.ifzq.gtimg.cn 前复权日线 250 根", "fetched_at": fetched_at},
        {"item": "个股财务指标", "source": C.SRC_EASTMONEY,
         "detail": "F10 主要财务指标（ROE/增速/负债率/现金流）", "fetched_at": fetched_at},
        {"item": "消息面快讯", "source": C.SRC_EM_NEWS,
         "detail": f"7x24 快讯，窗口：{window_desc}", "fetched_at": fetched_at},
        {"item": "指数与市场广度", "source": C.SRC_EASTMONEY,
         "detail": "ulist.np 指数快照（含涨跌家数 f104/f105/f106）", "fetched_at": fetched_at},
        {"item": "研判引擎", "source": market_fc.get("engine", "rule"),
         "detail": "LLM 研判" if market_fc.get("llm_used") else "确定性规则（LLM 未启用）",
         "fetched_at": fetched_at},
    ]

    gaps = []
    no_fund = [s for s in stock_results if s["fundamental"].get("score") is None]
    if no_fund:
        gaps.append(f"财务数据缺口 {len(no_fund)} 只（含港股 F10 未覆盖标的），相关基本面层已标记「数据不足」")
    no_kline = [s for s in stock_results if s["technical"].get("score") is None]
    if no_kline:
        gaps.append(f"K线数据缺口 {len(no_kline)} 只，技术面层已标记「数据不足」")
    # P0-1：守卫相关的缺口必须如实标注
    if not guard["verified"]:
        gaps.append("交易日历未校验：目标交易日按工作日推断，节假日可能不准（补齐 market_calendar 后自动生效）")
    if not forced and guard["closed_markets"]:
        closed = "/".join(MARKET_LABEL.get(m, m) for m in guard["closed_markets"])
        gaps.append(f"{closed}今日休市：相关标的未产出预测")

    result = {
        "meta": {
            "run_id": run_id,
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "report_date": now.strftime("%Y-%m-%d"),
            "run_weekday": WEEKDAYS[now.weekday()],
            "news_window": window_desc,
            # P0-1
            "is_trading_day": 1,
            "skipped_reason": None,
            "target_date": target_dates["A"],          # 主口径（A股），分市场见 target_dates
            "target_dates": target_dates,
            "target_date_verified": target_verified,
            "calendar_verified": guard["verified"],
            "run_type": "manual" if forced else "scheduled",
        },
        "pool": pool,
        "market_forecast": market_fc,
        "stocks": stock_results,
        "news": {"count": len(news), "sentiment": sent},
        "news_list": news,
        "sources": sources,
        "gaps": gaps,
        "backtest": D.backtest_summary(),
    }

    html_text = R.render_report(result)
    # P0-4：非有限浮点（inf/nan）必须清洗，否则落盘/入库的是非法 JSON
    json_text = JU.dumps(result, ensure_ascii=False, indent=1, default=str)

    # 同时落文件（便于直接归档）与入库（便于统一备份）
    html_path = C.REPORTS_DIR / f"report_{run_id}.html"
    json_path = C.REPORTS_DIR / f"report_{run_id}.json"
    html_path.write_text(html_text, encoding="utf-8")
    json_path.write_text(json_text, encoding="utf-8")
    (C.REPORTS_DIR / "latest.txt").write_text(html_path.name, encoding="utf-8")

    result["_html_path"] = str(html_path)
    result["_html_text"] = html_text
    result["_json_text"] = json_text
    D.save_run(result)

    elapsed = time.time() - t0
    log.info("==== pipeline 完成 %s，耗时 %.1fs ====", html_path, elapsed)
    log.info("大盘判断：%s（综合分 %s，引擎 %s）",
             market_fc.get("trend"), market_fc.get("composite_score"), market_fc.get("engine"))
    if task_id:
        try:
            D.log_task_finish(task_id, "succeeded",
                              f"stocks={len(stock_results)} target={target_dates['A']}")
        except Exception as e:  # noqa: BLE001
            log.warning("任务日志更新失败：%s", e)
    return {
        "html": str(html_path), "json": str(json_path), "elapsed": elapsed,
        "stocks": len(stock_results), "market_trend": market_fc.get("trend"),
        "engine": market_fc.get("engine"), "backtest": bt,
        "target_dates": target_dates, "skipped": False,
    }


if __name__ == "__main__":
    try:
        summary = run()
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        sys.exit(0)
    except Exception:
        traceback.print_exc()
        if _LAST_TASK_ID:
            try:
                D.log_task_finish(_LAST_TASK_ID, "failed", traceback.format_exc()[-1500:])
            except Exception:  # noqa: BLE001
                pass
        sys.exit(1)
