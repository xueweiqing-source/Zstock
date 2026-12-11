#!/usr/bin/env python3
"""全量个股主数据同步（stock_master）—— M2 股票池搜索 / M3 回测标的底座

用法：
    python deploy/sync_stock_master.py                    # 同步 A 股 + 港股（默认）
    python deploy/sync_stock_master.py --markets A,HK,US   # 含美股
    python deploy/sync_stock_master.py --dry-run           # 只统计不落库
    python deploy/sync_stock_master.py --max-pages 3       # 调试：每市场只翻 3 页
    python deploy/sync_stock_master.py --no-delist         # 不标记退市

数据口径（2026-12-08 实测）：
- 源：东财 `clist` 分页，一页最多 100 条（传更大也只回 100），按 **代码升序** 翻页
  （按价格排序会随行情变动导致翻页错位丢股）
- 量：A 股 5935 / 港股 2932 / 美股 13890
- 热点标记：复用 `build_stock_pool()`（A股人气榜∪同花顺热股；港股成交额∪涨幅榜代理）
- 拼音首字母：`services.pinyin`（GB2312 分段，零依赖）
- ST 判定：名称含 `ST`（含 `*ST`）即置 1

三条硬约束：
1. **热点池拉空则中止整轮**：`is_hot` 是全覆盖语义，热点全空时写库会把股票池默认列表清空
2. **某市场有分页失败则不标记退市**：半途失败会把大批正常标的误标 delisted
3. **拿不到的字段留 NULL 不猜**（英文名 / 每手股数 / 行业）
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config as C  # noqa: E402
import db as D  # noqa: E402
from services.pinyin import initials  # noqa: E402
from services.providers import eastmoney as EM  # noqa: E402
from services.providers.pool import build_stock_pool  # noqa: E402

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("sync_stock_master")

PAGE_SIZE = 100          # 东财 clist 单页上限，实测传 500/1000 仍只回 100
PAGE_SLEEP = 0.35        # 分页礼貌间隔（秒）：228 页全量约 80s，不至于触发 IP 限流
MAX_FAIL_RATIO = 0.05    # 单市场允许的失败页比例，超过即视为该轮不可信

CURRENCY = {"SH": "CNY", "SZ": "CNY", "BJ": "CNY", "HK": "HKD", "US": "USD"}


def build_hot_map(with_us: bool = False) -> Dict[Tuple[str, str], Tuple[int, str]]:
    """热点池 → {(market, code): (rank, source)}。

    热点池完全为空时抛错中止：`is_hot` 全覆盖写库，空热点会把股票池默认列表清空。

    **美股热点单独取，不并进 build_stock_pool()**（2026-12-10）：
    那个函数是**每日预测流水线的输入**，把美股塞进去会让 pipeline 开始预测美股，
    超出 PRD §6.3「股票池底座」的范围（美股纳入预测是另一件事，要单独评估
    交易时段/币种/对账口径）。这里只给主数据打热点标记，不动预测池。
    """
    pool = build_stock_pool()
    hot: Dict[Tuple[str, str], Tuple[int, str]] = {}
    for item in pool.get("pool") or []:
        code, mkt = item.get("code"), item.get("market")
        if not code or not mkt:
            continue
        rank = item.get("rank")
        detail = ",".join(item.get("sources_detail") or []) or "热点榜"
        hot[(mkt, code)] = (int(rank) if rank else 9999, detail[:64])
    if not hot:
        raise RuntimeError(
            "热点池为空（东财人气榜/同花顺/港股榜全部不可用），中止同步："
            "此时写库会把已标记的热点股全部清空")
    log.info("热点池 %d 只（%s）", len(hot),
             ", ".join(pool.get("notes") or ["无降级说明"]))

    if with_us:
        us = EM.fetch_us_by_amount(C.TOP_N_HK)
        if us:
            for item in us:
                code = item.get("code")
                if not code:
                    continue
                hot[("US", code)] = (int(item.get("rank") or 9999),
                                     (item.get("source_detail") or "成交额榜")[:64])
            log.info("美股热点 %d 只（成交额榜代理口径，含 ETF）", len(us))
        else:
            # 美股榜不可用不中止整体同步：A/HK 的热点仍然有效。
            # 但必须如实告警——否则美股 is_hot 会被全量写 0，静默清空热点。
            log.warning("美股成交额榜不可用，本轮美股不标热点（A/HK 热点不受影响）")
    return hot


def sync_market(market: str, hot: Dict[Tuple[str, str], Tuple[int, str]],
                max_pages: int, dry_run: bool, delist: bool = True) -> Dict:
    """同步单个市场，返回统计。逐页 upsert，不把全量攒在内存里。"""
    started = C.now_bj().strftime("%Y-%m-%d %H:%M:%S")
    seen: Set[str] = set()
    written = 0
    failed_pages: List[int] = []
    page = 1
    total = 0

    while True:
        if max_pages and page > max_pages:
            log.info("[%s] 已达 --max-pages=%d，停止翻页（total=%d）",
                     market, max_pages, total)
            break
        rows, page_total = EM.fetch_stock_list(market, page=page, page_size=PAGE_SIZE)
        if page == 1:
            total = page_total
            if not total:
                log.warning("[%s] 首页即空，该市场本轮跳过", market)
                break
            log.info("[%s] 全量 %d 只，预计 %d 页", market, total,
                     (total + PAGE_SIZE - 1) // PAGE_SIZE)
        if not rows:
            if page_total and page <= (page_total + PAGE_SIZE - 1) // PAGE_SIZE:
                failed_pages.append(page)
                log.warning("[%s] 第 %d 页返回空（total 说还有），记一次失败", market, page)
            else:
                break
        for r in rows:
            if r["code"] in seen:
                continue        # 翻页偶发重叠，去重
            seen.add(r["code"])
            name = r.get("name") or ""
            rank, src = hot.get((r["market"], r["code"]), (None, None))
            # ST 是 A 股独有的风险警示制度。美股/港股没有，**一律 0**：
            # 按"名称含 ST"判会把美股中文名里带 ST 字母的（如 "Star..." 音译）误标，
            # 更会把大量美股 ETF（代码/名称含 ST）当成风险股。
            is_st = 1 if (r["market"] in ("SH", "SZ", "BJ")
                          and "ST" in name.upper()) else 0
            r.update({
                "name_pinyin": initials(name) or None,
                "currency": CURRENCY.get(r["market"], "CNY"),
                "is_st": is_st,
                "is_hot": 1 if rank is not None else 0,
                "hot_rank": rank,
                "hot_source": src,
                # 东财清单含已退市标的（f2 为 "-"）。无报价 → 当前不可交易，标 suspended；
                # 真正"本轮消失"的才在收尾时标 delisted（见 mark_delisted_by_sync）
                "status": "active" if r.pop("has_quote", False) else "suspended",
                "synced_at": started,
            })
        if not dry_run and rows:
            written += D.upsert_stock_master(rows)
        if len(seen) >= total:
            break
        page += 1
        time.sleep(PAGE_SLEEP)

    cover = (len(seen) / total * 100) if total else 0.0
    log.info("[%s] 本轮 %d/%d 只（覆盖 %.1f%%），写入 %d，失败页 %d",
             market, len(seen), total, cover, written, len(failed_pages))

    delisted = 0
    all_ok = not failed_pages and total > 0 and len(seen) >= total * (1 - MAX_FAIL_RATIO)
    if not dry_run and all_ok and delist:
        delisted = D.mark_delisted_by_sync(market, started)
        if delisted:
            log.info("[%s] 标记退市 %d 只（本轮未出现）", market, delisted)
    elif not dry_run and all_ok:
        log.info("[%s] --no-delist，跳过退市标记", market)
    elif not dry_run:
        log.warning("[%s] 覆盖不足或不完整，跳过退市标记（防止误标）", market)

    return {
        "market": market, "total": total, "seen": len(seen),
        "written": written, "delisted": delisted,
        "failed_pages": failed_pages, "complete": all_ok,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="全量个股主数据同步")
    # 默认含 US（§6.3 美股底座）：默认值若漏 US，定时任务与手动重跑会让
    # 13907 只美股主数据停在首次同步那天，退市/改名都不会更新
    ap.add_argument("--markets", default="A,HK,US",
                    help="逗号分隔：A,HK,US（默认 A,HK,US）")
    ap.add_argument("--dry-run", action="store_true", help="只抓取统计，不落库")
    ap.add_argument("--max-pages", type=int, default=0, help="每市场最多翻几页（0=不限）")
    ap.add_argument("--no-delist", action="store_true", help="不标记退市")
    args = ap.parse_args()

    markets = [m.strip().upper() for m in args.markets.split(",") if m.strip()]
    bad = [m for m in markets if m not in EM.STOCK_LIST_FS]
    if bad:
        log.error("不支持的市场：%s（可选 %s）", bad, list(EM.STOCK_LIST_FS))
        return 2

    t0 = time.time()
    task_id = None if args.dry_run else D.log_task_start(
        "sync_stock_master", {"markets": markets, "dry_run": args.dry_run})
    try:
        hot = build_hot_map(with_us="US" in markets)
    except Exception as e:  # noqa: BLE001
        log.error("%s", e)
        if task_id:
            D.log_task_finish(task_id, "failed", str(e))
        return 1

    if args.no_delist:
        log.info("--no-delist：本轮不标记退市")

    results = []
    for mkt in markets:
        try:
            res = sync_market(mkt, hot, args.max_pages, args.dry_run,
                              delist=not args.no_delist)
        except Exception as e:  # noqa: BLE001
            log.exception("[%s] 同步失败：%s", mkt, e)
            res = {"market": mkt, "total": 0, "seen": 0, "written": 0,
                   "delisted": 0, "failed_pages": [], "complete": False, "error": str(e)}
        results.append(res)

    elapsed = time.time() - t0
    print("\n" + "=" * 66)
    print(f"{'市场':<6}{'总量':>8}{'本轮':>8}{'覆盖':>9}{'写入':>8}{'退市':>6}  完整")
    for r in results:
        cover = (r["seen"] / r["total"] * 100) if r["total"] else 0
        print(f"{r['market']:<6}{r['total']:>8}{r['seen']:>8}{cover:>8.1f}%"
              f"{r['written']:>8}{r['delisted']:>6}  {'是' if r['complete'] else '否'}")
    print("=" * 66)
    print(f"耗时 {elapsed:.1f}s" + ("（dry-run，未落库）" if args.dry_run else ""))
    if not args.dry_run:
        for st in D.stock_master_stats():
            print(f"  库内 {st['market']}: 共 {st['total']} / 在市 {st['active']} / "
                  f"停牌‑退市 {st['suspended']} / 热点 {st['hot']} / ST {st['st']} / "
                  f"有拼音 {st['with_pinyin']} / 最近同步 {st['last_sync']}")

    failed = [r["market"] for r in results if not r["complete"]]
    if task_id:
        D.log_task_finish(
            task_id, "succeeded" if not failed else "failed",
            f"markets={','.join(r['market'] for r in results)} "
            f"written={sum(r['written'] for r in results)} "
            f"incomplete={','.join(failed) or 'none'} elapsed={elapsed:.0f}s")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
