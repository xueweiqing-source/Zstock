#!/usr/bin/env python3
"""同步交易日历 `market_calendar`（A 股 / 港股）

为什么需要这个脚本：
    `services/session.py` 的交易日守卫靠 `market_calendar` 判断"今天是否开市"、
    "次一交易日是哪天"。表里没数据时它会**降级成"周一至周五就是交易日"**
    并置 `calendar_verified=False`——平时看不出问题，但遇到春节/国庆就会在
    休市日产出预测（僵尸预测，P0-1 的根因），并污染后续回测基准。
    2026-12-08 实测：这张表一直是 0 行，全站交易日判断都在降级状态。

数据怎么来（两段拼接，缺一不可）：
1. **历史**（今天及以前）：用指数日线反推——**有 K 线即为交易日**。
   选指数而不是个股，因为指数不会停牌；港股台风休市那天自然没有 K 线，
   也能被如实识别，不需要额外维护台风名单。
2. **未来**（明天之后）：指数日线不含未来，只能按「周一至周五 − 法定假期」生成。
   假期数据见 `services/holidays.py`（来源为国务院/香港政府宪报公布）。
   目标年份未收录时**告警并停止生成**，绝不按工作日瞎猜。

只同步 A 和 HK：
    预测链路只产出 A 股与港股（`run_pipeline` 的 target_dates 只有这两个市场），
    其余市场（US/JP/KR/SG/IN/UK/DE/FR）继续走工作日降级并如实标
    `calendar_verified=false`，不伪造"已校验"。

用法：
    python deploy/sync_calendar.py                    # A + HK，默认范围
    python deploy/sync_calendar.py --markets A        # 只同步 A 股
    python deploy/sync_calendar.py --ahead 800        # 未来生成 800 天
    python deploy/sync_calendar.py --dry-run          # 只打印不写库

建议 cron：每周一次即可（历史段每次都用最新日线覆盖，可自愈临时休市）。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config as C      # noqa: E402
import db as D          # noqa: E402
from services import holidays as H  # noqa: E402
from services import providers as S  # noqa: E402

# 市场 -> (指数市场, 指数代码, 指数名)。必须是**指数**，个股会因停牌误判。
MARKET_INDEX = {
    "A": ("SH", "000001", "上证指数"),
    "HK": ("HK", "HSI", "恒生指数"),
}

WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _d(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def build_history(market: str, rows: list) -> tuple:
    """历史段：由指数日线反推。返回 (日历行列表, 首个交易日, 最后一个交易日)。"""
    trading = {r["date"] for r in rows if r.get("date")}
    if not trading:
        return [], None, None
    d0, d1 = _d(min(trading)), _d(max(trading))
    out = []
    cur = d0
    while cur <= d1:
        key = cur.isoformat()
        is_open = key in trading
        note = None
        if not is_open:
            # 历史段能确定的只有"那天没有 K 线 = 没开市"；具体原因（法定假期 /
            # 台风 / 交易所临时休市）只有节假日表覆盖的年份才知道，其余就如实写"休市"。
            note = H.note_of(market, key) or ("周末" if cur.weekday() >= 5 else "休市")
        out.append({"date": key, "is_trading_day": 1 if is_open else 0, "note": note})
        cur += timedelta(days=1)
    return out, d0, d1


def build_future(market: str, after: date, ahead_days: int) -> tuple:
    """未来段：工作日 − 法定假期。返回 (日历行列表, 实际生成到的最后一天, 告警)。"""
    years = set(H.covered_years(market))
    out, warn = [], ""
    cur = after + timedelta(days=1)
    last = cur + timedelta(days=ahead_days - 1)
    stop_at = None
    for y in range(cur.year, last.year + 1):
        if y not in years:
            stop_at = date(y, 1, 1) - timedelta(days=1)
            warn = (f"{market} 缺少 {y} 年法定假期数据（services/holidays.py），"
                    f"未来日历只生成到 {stop_at}；请补录后再跑")
            break
    if stop_at:
        last = min(last, stop_at)

    while cur <= last:
        key = cur.isoformat()
        hol = H.note_of(market, key)
        is_open = cur.weekday() < 5 and not hol
        out.append({
            "date": key,
            "is_trading_day": 1 if is_open else 0,
            "note": hol or ("周末" if cur.weekday() >= 5 else None),
        })
        cur += timedelta(days=1)
    return out, last, warn


def sync_market(market: str, back_days: int, ahead_days: int, dry_run: bool) -> dict:
    mkt, code, label = MARKET_INDEX[market]
    print(f"\n===== {market}（{label} {mkt}/{code}）=====")

    rows = S.fetch_index_kline(mkt, code, days=back_days)
    if not rows:
        raise RuntimeError(
            f"{market} 指数日线抓取失败（{label}），无法反推历史交易日。\n"
            "  交易日历宁可不动，也不能用不完整的数据覆盖 —— 请稍后重试。")

    hist, d0, d1 = build_history(market, rows)
    fut, fut_last, warn = build_future(market, d1, ahead_days)
    if warn:
        print(f"  [警告] {warn}")

    all_rows = hist + fut
    n_open_hist = sum(1 for r in hist if r["is_trading_day"])
    n_open_fut = sum(1 for r in fut if r["is_trading_day"])
    print(f"  历史段 {d0} ~ {d1}：{len(hist)} 天，交易日 {n_open_hist}")
    print(f"  未来段 {d1 + timedelta(days=1)} ~ {fut_last}：{len(fut)} 天，交易日 {n_open_fut}")

    # 自检：日历里"最近的交易日"必须就是指数最后一根 K 线那天，
    # 否则说明反推逻辑或时区出了问题（比如把今天误判成休市）
    if hist and hist[-1]["is_trading_day"] != 1:
        raise RuntimeError(
            f"{market} 自检失败：指数最后有行情的 {d1} 在日历里被判为非交易日")

    if dry_run:
        print("  [dry-run] 样例（前 5 / 后 5）：")
        for r in all_rows[:5] + all_rows[-5:]:
            flag = "开市" if r["is_trading_day"] else "休市"
            print(f"    {r['date']} {WEEKDAY_CN[_d(r['date']).weekday()]} {flag}"
                  f" {r.get('note') or ''}")
        return {"market": market, "rows": len(all_rows), "written": 0,
                "range": (str(d0), str(fut_last)), "warn": warn}

    written = D.upsert_calendar(market, all_rows)
    print(f"  已写入 {written} 行（幂等 upsert）")
    return {"market": market, "rows": len(all_rows), "written": written,
            "range": (str(d0), str(fut_last)), "warn": warn}


def main() -> int:
    ap = argparse.ArgumentParser(description="同步 market_calendar（A 股 / 港股）")
    ap.add_argument("--markets", default="A,HK", help="逗号分隔，默认 A,HK")
    ap.add_argument("--back", type=int, default=640,
                    help="历史反推取多少根指数日线，默认 640（腾讯单次上限，约 2.5 年）")
    ap.add_argument("--ahead", type=int, default=400, help="未来生成天数，默认 400")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写库")
    args = ap.parse_args()

    wanted = [m.strip().upper() for m in args.markets.split(",") if m.strip()]
    bad = [m for m in wanted if m not in MARKET_INDEX]
    if bad:
        print(f"[错误] 不支持的市场 {bad}；仅支持 {sorted(MARKET_INDEX)}")
        print("       其余市场（US/JP/KR/SG/IN/UK/DE/FR）暂无可靠日历源，保持工作日降级。")
        return 2

    print("=" * 68)
    print(f"交易日历同步：{wanted}  {'(dry-run)' if args.dry_run else ''}")
    print("=" * 68)
    D.init_db()

    # 任务可观测性（PRD §9.3）：定时执行也要留痕，否则任务状态页看不到这条调度。
    # dry-run 不写库，同样不记任务日志。
    task_id = None if args.dry_run else D.log_task_start(
        "sync_calendar", {"markets": wanted, "back": args.back, "ahead": args.ahead})

    results, failed = [], []
    for m in wanted:
        try:
            results.append(sync_market(m, args.back, args.ahead, args.dry_run))
        except Exception as e:  # noqa: BLE001  单个市场失败不影响其它市场
            print(f"  [失败] {m}: {e}")
            failed.append((m, str(e)))

    print("\n" + "=" * 68)
    for r in results:
        print(f"  {r['market']}: {r['range'][0]} ~ {r['range'][1]}  "
              f"{r['rows']} 天 / 写入 {r['written']} 行")
    if failed:
        print(f"  失败 {len(failed)} 个市场：{[m for m, _ in failed]}")
    print("=" * 68)
    print("提示：日历生效后 services/session.py 的 calendar_verified 会变 True，"
          "日志不再出现「交易日历无数据」告警。")
    if task_id:
        D.log_task_finish(
            task_id, "succeeded" if not failed else "failed",
            f"markets={','.join(wanted)} written={sum(r['written'] for r in results)} "
            + (f"failed={','.join(m for m, _ in failed)}" if failed else "failed=none"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
