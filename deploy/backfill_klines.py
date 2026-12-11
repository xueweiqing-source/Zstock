#!/usr/bin/env python3
"""历史 K 线回补：把后复权日线批量写入 klines 表，为量化回测积累数据底座

用法（项目根目录执行；SQLite 兜底时无需 DB_* 环境变量，生产与 pipeline 用同一套环境变量）：
    python deploy/backfill_klines.py --list                 # 查看当前覆盖情况
    python deploy/backfill_klines.py --auto                 # 每日低峰调度用：只补缺口，限量限速
    python deploy/backfill_klines.py                        # 回补 pool_items 出现过的全部标的
    python deploy/backfill_klines.py --since 2023-01-01     # 只补指定日期以来
    python deploy/backfill_klines.py --codes 600519.SH,00700.HK   # 指定标的（code.market）
    python deploy/backfill_klines.py --market HK --since 2024-01-01  # 只补港股
    python deploy/backfill_klines.py --limit 5              # 只跑前 5 只（冒烟测试）
    python deploy/backfill_klines.py --auto --budget 50 --dry-run  # 看本轮会动哪些，不落库

口径：默认 fq=hfq（后复权）——历史值不随新增除权事件变动，适合长期落库；
与 run_pipeline 每日增量落库同口径，可重复执行（幂等覆盖）。

`--auto` 与全量回补的区别（P0-6）：

- **目标集合**：predictions 覆盖到的标的 ∪ 历史热股池（`db.bt_requested_codes()`）。
  预测覆盖的标的优先级最高——回测样本和 1.x 那批预测的结算都靠它。
- **只补缺口**：已有数据且 `max_date` 已经到最近交易日的标的直接跳过，不重复拉 640 根。
  起始日按 `min_date` 向前补（库里已有的部分不重拉）。
- **断点续跑**：按「最久没更新」（`klines.max(updated_at)`）升序排队，每轮处理
  `--budget` 只，下一轮自然接着上次最旧的那些——不需要额外的游标表，也不怕中途挂掉。
- **限速**：每只之间 `--sleep` 秒（默认 0.4s），遇到源限流类异常直接停本轮，
  下一轮（次日）继续，不做无意义重试。
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config as C      # noqa: E402
import db as D          # noqa: E402
from services import providers as S  # noqa: E402

BARS_CAP = 640             # 腾讯接口单次返回上限（实测 640/641 根封顶）

# 老标的只要「最新一根」离今天不超过这么多自然日就算已覆盖（跨长假也够用）：
# 20 个自然日 ≈ 14 个交易日，足以覆盖春节/国庆 + 几个周末。
FRESH_DAYS = 20
# `--auto` 的默认起始日：比 pipeline 的历史回补更早，2023 之后足够跑跨年策略
AUTO_SINCE = "2023-01-01"


def load_pool_codes(market_filter: str = "") -> list:
    """从 pool_items 取历史出现过的全部标的（回测必须用'当时在池'的标的，这里做全量积累）"""
    with D.get_conn() as conn:
        cur = D._exec(conn, "SELECT DISTINCT code, market FROM pool_items ORDER BY market, code")
        rows = D._rows(cur)
    out = [(r["code"], r["market"]) for r in rows]
    if market_filter:
        out = [x for x in out if x[1].upper() == market_filter.upper()]
    return out


def parse_codes_arg(codes_arg: str, market_filter: str = "") -> list:
    """解析 --codes 600519.SH,00700.HK；无市场后缀时需 --market 配合"""
    out = []
    for item in codes_arg.split(","):
        item = item.strip()
        if not item:
            continue
        if "." in item:
            code, mkt = item.rsplit(".", 1)
            out.append((code.strip(), mkt.strip().upper()))
        elif market_filter:
            out.append((item, market_filter.upper()))
        else:
            print(f"  [跳过] {item}：缺市场后缀（写成 600519.SH / 00700.HK）且未给 --market")
    return out


def backfill_one(code: str, market: str, since: str, fq: str) -> int:
    """以 end 为游标向前翻页抓取并 upsert，返回累计写入行数。

    实测接口行为：A 股 fqkline 认 start/end 区间，港股 hkfqkline 只认 end+count
    （忽略 start）。统一按 end 翻页：每次取到 end 为止最近 BARS_CAP 根，
    再把 end 拨到已取最旧一日之前继续，直到覆盖 since 或取不到数据。
    多取到 since 之前的行会一并落库（幂等且更早历史是加分项）。
    """
    since_d = datetime.strptime(since, "%Y-%m-%d")
    end = C.now_bj()
    total = 0
    prev_oldest = ""
    # 北交所腾讯只有不复权数据：落库口径必须如实标 ""，不能标成 hfq/qfq
    actual_fq = fq if S.kline_fq_supported(market) else ""
    if actual_fq != fq:
        print(f"  [口径] {market} {code} 不支持 {fq} 复权，按不复权落库（fq_type=''）")
    while end >= since_d:
        got = S.fetch_kline_ex(market, code, days=BARS_CAP, fq=fq,
                               end=end.strftime("%Y-%m-%d"))
        rows = got["rows"]
        if not rows:
            break
        # 口径以**实际返回**为准：fqkline 被 WAF 拦/限流时 provider 会降级成不复权，
        # 这种数据不能标成 hfq 落进回测底座（口径污染事后无法辨别）。
        if got["fq"] != actual_fq:
            print(f"  [跳过] {market} {code} 请求 {fq or '不复权'} 实际拿到 "
                  f"{got['fq'] or '不复权'}，口径不符不落库")
            break
        total += D.upsert_klines(code, market, rows, fq_type=actual_fq)
        oldest = rows[0]["date"]          # 返回为日期升序，首行即最旧
        if oldest <= since:
            break
        if oldest == prev_oldest:         # 无进展保护，防接口异常死循环
            break
        prev_oldest = oldest
        end = datetime.strptime(oldest, "%Y-%m-%d") - timedelta(days=1)
    return total


_RATE_LIMIT_MARKS = (
    "RemoteDisconnected", "Connection aborted", "Connection reset",
    "ConnectionResetError", "Connection refused", "429", "Too Many Requests",
    "Remote end closed connection", "限流", "操作频繁",
)


def _is_rate_limit(exc: BaseException) -> bool:
    """判断异常是否属于「源端限流/断连」——这类错误重试无意义，应立即收工。"""
    text = f"{type(exc).__name__}: {exc}"
    return any(m in text for m in _RATE_LIMIT_MARKS)


def plan_auto(since: str = AUTO_SINCE) -> list:
    """生成 `--auto` 的回补计划：[(priority, code, market, since, reason)]。

    优先级（数字小者先跑）——**先广度、后深度**：
      0 无数据          回测/结算完全用不上，收益最大
      1 尾部过期        已有历史但停在旧日期，回测区间会被截断
      2 头部不足        有数据但起点晚于 `since`，影响长周期策略
      3 已覆盖          跳过，不出现在计划里

    同优先级内按 `klines.max(updated_at)` 升序 —— 最久没动的先跑，
    天然实现「断点续跑」：中途挂了，下一轮还是从最旧的那批接着来。
    """
    cov = {(r["code"], str(r["market"]).upper()): r for r in D.kline_coverage()}
    fresh_before = (C.now_bj() - timedelta(days=FRESH_DAYS)).strftime("%Y-%m-%d")

    plan = []
    for t in D.bt_requested_codes():
        code, market = t["code"], str(t["market"]).upper()
        c = cov.get((code, market))
        if not c:
            plan.append((0, code, market, since, "无数据", ""))
            continue
        max_d, min_d = str(c["max_date"]), str(c["min_date"])
        last_write = str(c.get("last_write") or "")
        if max_d < fresh_before:
            # 增量补尾：从已有最新一根往前翻，不重拉历史
            plan.append((1, code, market, max_d, f"尾部停在 {max_d}", last_write))
        elif min_d > since:
            plan.append((2, code, market, since, f"起点 {min_d} 晚于 {since}", last_write))
    plan.sort(key=lambda x: (x[0], x[5], x[1], x[2]))
    return plan


def run_auto(budget: int = 120, since: str = AUTO_SINCE, fq: str = "hfq",
             sleep_sec: float = 0.4, dry_run: bool = False) -> dict:
    """`--auto` 模式：按计划限量限速回补，遇限流立即收工（下一轮继续）。"""
    plan = plan_auto(since)
    picked = plan[:budget] if budget > 0 else plan
    stat = {"planned": len(plan), "picked": len(picked), "ok": 0, "fail": 0,
            "written": 0, "stopped_by": "", "by_reason": {}}
    for p in plan:
        stat["by_reason"][p[4]] = stat["by_reason"].get(p[4], 0) + 1
    if not picked:
        print(f"无缺口可补（目标 {len(plan)} 个、已覆盖全部新鲜）。")
        return stat

    print(f"本轮计划 {len(picked)}/{len(plan)} 只，起始日按计划各自决定，fq={fq or 'raw'}"
          f"{'（DRY-RUN，不落库）' if dry_run else ''}")
    if dry_run:
        for pri, code, market, since_d, reason, _lw in picked:
            print(f"  [P{pri}] {code}.{market}  since={since_d}  ({reason})")
        return stat

    t0 = time.time()
    for i, (pri, code, market, since_d, reason, _lw) in enumerate(picked, 1):
        try:
            n = backfill_one(code, market, since_d, fq)
            stat["written"] += n
            stat["ok"] += 1
            print(f"  [{i}/{len(picked)}] P{pri} {code}.{market}: +{n} 行（{reason}）")
        except Exception as e:  # noqa: BLE001
            if _is_rate_limit(e):
                stat["stopped_by"] = f"{code}.{market} 遇限流/断连：{type(e).__name__}"
                print(f"  [{i}/{len(picked)}] {code}.{market}: 源端限流，本轮立即收工"
                      f"（已完成 {stat['ok']} 只，剩余下一轮继续）")
                break
            stat["fail"] += 1
            print(f"  [{i}/{len(picked)}] {code}.{market}: 失败 {type(e).__name__}: {e}")
        if sleep_sec > 0 and i < len(picked):
            time.sleep(sleep_sec)
    print(f"完成：成功 {stat['ok']}，失败 {stat['fail']}，累计写入 {stat['written']} 行，"
          f"耗时 {time.time() - t0:.0f}s" + (f"；{stat['stopped_by']}" if stat["stopped_by"] else ""))
    return stat


def show_coverage() -> None:
    rows = D.kline_coverage()
    if not rows:
        print("klines 表为空——先跑一次回补或每日 pipeline。")
        return
    print(f"{'code':<10} {'market':<7} {'起':<12} {'止':<12} {'bars':>6}  最后写入")
    total = 0
    for r in rows:
        print(f"{r['code']:<10} {r['market']:<7} {str(r['min_date']):<12} "
              f"{str(r['max_date']):<12} {r['bars']:>6}  {r['last_write'] or '-'}")
        total += r["bars"]
    print(f"合计 {len(rows)} 个标的，{total} 行。")


def main() -> int:
    ap = argparse.ArgumentParser(description="历史 K 线回补（后复权，幂等）")
    ap.add_argument("--since", default="2020-01-01", help="回补起始日 YYYY-MM-DD，默认 2020-01-01")
    ap.add_argument("--codes", default="", help="指定标的，逗号分隔，如 600519.SH,00700.HK")
    ap.add_argument("--market", default="", help="市场过滤 SH/SZ/BJ/HK")
    ap.add_argument("--fq", default="hfq", choices=["hfq", "qfq", ""],
                    help="复权口径，默认 hfq（后复权，量化口径）")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 只（冒烟测试用），0=不限")
    ap.add_argument("--list", action="store_true", help="只查看覆盖情况，不抓取")
    # P0-6：定时调度入口（TASK_WHITELIST / scheduler 都用 --auto）
    ap.add_argument("--auto", action="store_true",
                    help="按预测覆盖标的+热股池自动找缺口回补（只补缺口、限量限速、断点续跑）")
    ap.add_argument("--budget", type=int, default=120,
                    help="--auto 单轮最多处理多少只（默认 120，0=不限）")
    ap.add_argument("--sleep", type=float, default=0.4,
                    help="--auto 每只之间的间隔秒数（默认 0.4，防源端限流）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不抓取不落库")
    args = ap.parse_args()

    D.init_db()
    if args.list:
        show_coverage()
        return 0

    if args.auto:
        # --auto 自带目标筛选与起始日推导，`--since` 仅作为「头部不足」的判定下界
        stat = run_auto(budget=args.budget,
                        since=args.since if args.since != "2020-01-01" else AUTO_SINCE,
                        fq=args.fq, sleep_sec=args.sleep, dry_run=args.dry_run)
        if args.dry_run:
            return 0
        return 0 if not stat["fail"] else 1

    targets = (parse_codes_arg(args.codes, args.market) if args.codes
               else load_pool_codes(args.market))
    if args.limit:
        targets = targets[: args.limit]
    if not targets:
        print("无标的可补：pool_items 为空且未指定 --codes。")
        return 1

    print(f"回补 {len(targets)} 个标的，自 {args.since} 起，口径 fq={args.fq or 'raw'}")
    t0 = time.time()
    ok = fail = 0
    written = 0
    for i, (code, market) in enumerate(targets, 1):
        try:
            n = backfill_one(code, market, args.since, args.fq)
            written += n
            ok += 1
            print(f"  [{i}/{len(targets)}] {code}.{market}: +{n} 行")
        except Exception as e:  # noqa: BLE001
            fail += 1
            print(f"  [{i}/{len(targets)}] {code}.{market}: 失败 {type(e).__name__}: {e}")
    print(f"完成：成功 {ok}，失败 {fail}，累计写入 {written} 行，"
          f"耗时 {time.time() - t0:.0f}s。覆盖情况：--list 查看。")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
