#!/usr/bin/env python3
"""烟蒂股全市场筛选入口（docs/需求-烟蒂股每日筛选.md §6）

手动执行入口（页面「立即重跑」调 API 在 web 进程内跑同一逻辑；原 22:30 定时任务
已于 2026-12-13 取消）。脚本自己写 task_logs（task_name=value_screen）。

用法：
    python deploy/value_screen.py                       # A股 + 港股，今日
    python deploy/value_screen.py --markets A           # 只跑 A 股
    python deploy/value_screen.py --date 2026-12-10     # 指定交易日（回补/复盘）
    python deploy/value_screen.py --backfill-dividend 500   # 港股分红冷启动回填 500 只后退出
    python deploy/value_screen.py --backfill-dividend-a 1990 # A 股分红宽窗回填后退出（一次性）
    python deploy/value_screen.py --dry-run             # 只算不写库
    python deploy/value_screen.py --force               # 非交易日也跑
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config as C                      # noqa: E402
import db as D                          # noqa: E402
from services import value_screen as VS  # noqa: E402
from services.session import is_open_day  # noqa: E402

log = logging.getLogger("value_screen")

TASK_NAME = "value_screen"


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _open_day(market_key: str, d: date) -> bool:
    """该市场当日是否开市；日历缺记录时按工作日降级（is_open_day 已处理）。"""
    try:
        ok, verified = is_open_day("A" if market_key == "A" else "HK", d)
    except Exception as e:              # noqa: BLE001  日历异常不该拦住筛选
        log.warning("交易日历判断失败 %s %s：%s，按开市处理", market_key, d, e)
        return True
    if not verified:
        log.warning("%s %s 交易日历无记录，按工作日降级判断：开市=%s", market_key, d, ok)
    return ok


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description="烟蒂股每日筛选（A股/港股）")
    ap.add_argument("--markets", default="A,HK", help="市场，逗号分隔：A,HK")
    ap.add_argument("--date", default="", help="交易日 YYYY-MM-DD，默认今日（北京时间）")
    ap.add_argument("--dry-run", action="store_true", help="只算不写库")
    ap.add_argument("--force", action="store_true", help="非交易日也执行")
    ap.add_argument("--backfill-dividend", type=int, default=0,
                    help="只回填港股分红缓存（N 只，0=不做）后退出")
    ap.add_argument("--backfill-dividend-a", type=int, default=0,
                    help="只回填 A 股分红缓存的起始年份（如 1990，0=不做）后退出")
    ap.add_argument("--hk-fetch-limit", type=int, default=400,
                    help="单轮港股逐只补拉上限（分红+财务各自计数）")
    args = ap.parse_args()

    markets = [m.strip().upper() for m in args.markets.split(",") if m.strip()]
    bad = [m for m in markets if m not in ("A", "HK")]
    if bad:
        log.error("不支持的市场：%s（可选 A,HK）", bad)
        return 2

    trade_date = _parse_date(args.date) if args.date else C.now_bj().date()

    if args.backfill_dividend:
        t0 = time.time()
        tid = None if args.dry_run else D.log_task_start(
            TASK_NAME, {"action": "backfill_dividend", "limit": args.backfill_dividend})
        st = VS.backfill_hk_dividends(limit=args.backfill_dividend, resume=True)
        msg = (f"港股分红回填 total={st['total']} todo={st['todo']} done={st['done']} "
               f"with_dividend={st['with_dividend']} errors={st['errors']} "
               f"elapsed={time.time() - t0:.0f}s")
        print(msg)
        if tid:
            D.log_task_finish(tid, "failed" if st["errors"] else "succeeded", msg)
        return 0 if not st["errors"] else 1

    if args.backfill_dividend_a:
        t0 = time.time()
        tid = None if args.dry_run else D.log_task_start(
            TASK_NAME, {"action": "backfill_dividend_a", "start_year": args.backfill_dividend_a})
        st = VS.backfill_a_dividends(args.backfill_dividend_a)
        msg = (f"A 股分红回填 start_year={st['start_year']} rows={st['rows']} "
               f"written={st['written']} codes={st['codes']} elapsed={time.time() - t0:.0f}s")
        print(msg)
        if tid:
            D.log_task_finish(tid, "succeeded" if st["written"] else "failed", msg)
        return 0 if st["written"] else 1

    closed = [m for m in markets if not _open_day(m, trade_date)]
    if closed and not args.force:
        log.info("%s 非交易日（%s），本次跳过：%s", ",".join(closed), trade_date, markets)
        if not args.dry_run:
            tid = D.log_task_start(TASK_NAME, {"markets": markets, "date": str(trade_date)})
            D.log_task_finish(tid, "skipped", f"非交易日 {trade_date}：{','.join(closed)}")
        return 0
    run_markets = markets if args.force else [m for m in markets if m not in closed]
    if not run_markets:
        return 0

    t0 = time.time()
    params = VS.params_from_config()
    tid = None if args.dry_run else D.log_task_start(
        TASK_NAME, {"markets": run_markets, "date": str(trade_date), "params": params})
    try:
        res = VS.run_screen(markets=run_markets, trade_date=trade_date, params=params,
                            persist=not args.dry_run, hk_fetch_limit=args.hk_fetch_limit)
    except Exception as e:              # noqa: BLE001
        log.exception("筛选异常：%s", e)
        if tid:
            D.log_task_finish(tid, "failed", f"{type(e).__name__}: {e}")
        return 1

    elapsed = time.time() - t0
    print("\n" + "=" * 72)
    print(f"交易日 {res['trade_date']}  run_id={res['run_id']}  状态={res['status']}")
    for mk, st in res["stage"].items():
        print(f"  [{mk}] 入榜 {res['counts'].get(mk, 0)} 只  耗时 {st.get('total_secs')}s")
        print(f"      行情 {st.get('quotes')} → 基础过滤后 {st.get('after_basic')}"
              f" → 分红/股息率后 {st.get('after_dividend')} → 同行门槛后 {st.get('passed')}")
        if st.get("dropped_basic"):
            print(f"      基础淘汰 {st['dropped_basic']}（成交额门槛 {st.get('turnover_min')}）")
        if st.get("dropped_dividend"):
            print(f"      分红淘汰 {st['dropped_dividend']}")
        if st.get("dropped_peer"):
            print(f"      同行淘汰 {st['dropped_peer']}")
        if mk == "HK":
            print(f"      港股缓存已覆盖 {st.get('hk_cached')} 只，本轮补拉 {st.get('hk_cache_missing')} 只"
                  f"（预算 {st.get('hk_fetch_budget')}）")
        if st.get("error"):
            print(f"      错误：{st['error']}")
        top = sorted(res["items"].get(mk) or [],
                     key=lambda x: (x["group_kind"], x.get("rank_no") or 0))[:10]
        for it in top:
            print(f"      #{it.get('rank_no'):<3}{it['market']}/{it['code']} {it['name']}"
                  f"  股息率 {it['yield_pct']}%  连续 {it['div_years']} 年"
                  f"  毛利率 {it.get('gross_margin_pct')}  ROE {it.get('roe_pct')}"
                  f"  净利率 {it.get('net_margin_pct')}  分 {it['score']}")
        more = len(res["items"].get(mk) or []) - 10
        if more > 0:
            print(f"      …另有 {more} 只")
    print("=" * 72)
    print(f"总耗时 {elapsed:.1f}s" + ("（dry-run，未落库）" if args.dry_run else ""))

    failed = [mk for mk, st in res["stage"].items() if st.get("error")]
    if tid:
        D.log_task_finish(
            tid, "failed" if failed else "succeeded",
            f"date={res['trade_date']} markets={','.join(run_markets)} "
            f"items={ {k: v for k, v in res['counts'].items()} } "
            f"errors={','.join(failed) or 'none'} elapsed={elapsed:.0f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
