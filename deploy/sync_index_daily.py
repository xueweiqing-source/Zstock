#!/usr/bin/env python3
"""指数日线落库（P0-5）：让休市/盘前也能拿到「前 1 交易日开/收」

**为什么需要**：PRD §5.1.2 要求指数卡片展示「今开 / 昨收」，且 A3 假设是"休市时取
最近交易日日线"。但 `index_daily` 表建成后一直是 0 行、代码零引用，卡片完全依赖实时
快照 —— 而快照在盘前/开盘瞬间可能给 0，于是首页出现「今开 0.00」这类假数据
（2026-12-11 实测 A股 5 个 + 港股 3 个指数全部命中）。本脚本补上落库与回补两条路径：

    每日快照（默认，收盘后跑）：把当日已收盘市场的开高低收写一行
    历史回补（--backfill N）：用东财 push2his 拉指数日线，补最近 N 个交易日

**口径约束**

- **0 值不写**：0 在指数口径下永远是"源此刻没给"，落库会把假值固化成历史。
- 快照只对**已收盘**的市场写入：交易中写入的开高低收是半成品，会污染"前 1 交易日"。
- 回补用 fqt=0（指数无复权概念），与实时价同一口径，可直接比对。

用法：
    python deploy/sync_index_daily.py                 # 每日快照（调度 16:40）
    python deploy/sync_index_daily.py --backfill 250  # 回补最近 250 个交易日
    python deploy/sync_index_daily.py --dry-run       # 只打印不写库
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config as C  # noqa: E402
import db as D  # noqa: E402
from services import indices as IDX  # noqa: E402
from services import providers as S  # noqa: E402
from services import session as SS  # noqa: E402

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("index_daily")

# 回补要跳过的分组：a_turnover 是"沪市/深市"成交额口径，不是指数
SKIP_GROUPS = {"a_turnover"}


def _index_universe() -> List[Dict[str, str]]:
    """[(secid, name, market, code)] —— 全市场指数清单（与首页卡片同一份映射）

    `secid` 是**日线口径**的 secid：个别港股指数实时/日线前缀不一致，
    由 `pool.KLINE_SECID` 改写；`code` 始终取原始 secid 的后缀，
    保证与首页卡片、`index_daily` 查询键一致。
    """
    out, seen = [], set()
    for group, mapping in S.MARKET_SECS.items():
        if group in SKIP_GROUPS:
            continue
        for secid, name in mapping.items():
            market = IDX.INDEX_MARKET.get(name)
            code = secid.split(".")[-1]
            if not market or (market, code) in seen:
                continue
            seen.add((market, code))
            out.append({"secid": S.KLINE_SECID.get(secid, secid), "name": name,
                        "market": market, "code": code})
    return out


def snapshot(dry_run: bool = False) -> Dict[str, Any]:
    """每日快照：已收盘市场写当日一行。"""
    cards = IDX.index_cards()          # 复用首页同一份装配逻辑（已做 0→None 归一）
    rows, skipped = [], {}
    for it in cards.get("items") or []:
        market, code = it.get("market"), it.get("code")
        if not market or not code:
            continue
        if it.get("is_trading") or it.get("status") != "CLOSED":
            skipped["未收盘/休市"] = skipped.get("未收盘/休市", 0) + 1
            continue
        if not it.get("price"):
            skipped["无现价"] = skipped.get("无现价", 0) + 1
            continue
        # 交易日期优先取交易所行情时间（更接近真实 session），退回市场本地日期
        qt = str(it.get("quote_time_local") or "")
        day = qt[:10] if len(qt) >= 10 else ""
        if not day:
            sess = SS.market_session(market)
            day = str(sess.get("local_now") or "")[:10]
        if not day:
            skipped["无日期"] = skipped.get("无日期", 0) + 1
            continue
        rows.append({"code": code, "market": market, "date": day,
                     "open": it.get("open"), "high": it.get("high"),
                     "low": it.get("low"), "close": it.get("price"),
                     "amount": it.get("amount")})
    n = 0 if dry_run else D.upsert_index_daily(rows)
    log.info("快照：候选 %d 条 → 写入 %d 条%s；跳过 %s",
             len(rows), n, "（DRY-RUN）" if dry_run else "", skipped or "无")
    return {"mode": "snapshot", "candidates": len(rows), "written": n,
            "skipped": skipped, "dry_run": dry_run}


def backfill(days: int = 250, dry_run: bool = False) -> Dict[str, Any]:
    """历史回补：按东财 secid 拉指数日线。"""
    total, ok, failed = 0, 0, []
    for item in _index_universe():
        try:
            rows = S.fetch_index_daily_klines(item["secid"], days)
        except Exception as e:  # noqa: BLE001
            log.warning("回补取数失败 %s(%s): %s", item["name"], item["secid"], e)
            rows = []
        if not rows:
            failed.append(f'{item["name"]}({item["secid"]})')
            continue
        payload = [{"code": item["code"], "market": item["market"],
                    "date": str(r["date"])[:10], "open": r.get("open"),
                    "high": r.get("high"), "low": r.get("low"),
                    "close": r.get("close"), "volume": r.get("volume")}
                   for r in rows]
        n = 0 if dry_run else D.upsert_index_daily(payload)
        total += len(payload)
        ok += 1
        log.info("  · %-10s %s 根（%s ~ %s）", item["name"], len(payload),
                 payload[0]["date"], payload[-1]["date"])
        _ = n
    log.info("回补完成：成功 %d 个指数 / 失败 %d 个；候选 %d 行%s",
             ok, len(failed), total, "（DRY-RUN）" if dry_run else "")
    if failed:
        log.warning("回补失败清单（数据源无数据，不编造）：%s", ", ".join(failed))
    return {"mode": "backfill", "ok": ok, "failed": failed,
            "candidates": total, "dry_run": dry_run}


def main() -> int:
    ap = argparse.ArgumentParser(description="指数日线落库")
    ap.add_argument("--backfill", type=int, default=0,
                    help="回补最近 N 个交易日（0 = 只做当日快照）")
    ap.add_argument("--dry-run", action="store_true", help="只打印不写库")
    args = ap.parse_args()

    D.init_db()
    task_id = None
    if not args.dry_run:
        try:
            task_id = D.log_task_start("sync_index_daily",
                                       {"backfill": args.backfill})
        except Exception as e:  # noqa: BLE001
            log.warning("任务日志写入失败：%s", e)
    try:
        if args.backfill > 0:
            r = backfill(days=args.backfill, dry_run=args.dry_run)
            msg = (f"回补 {r['ok']} 个指数（{r['candidates']} 行）"
                   f"，失败 {len(r['failed'])} 个")
        else:
            r = snapshot(dry_run=args.dry_run)
            msg = f"快照写入 {r['written']} 行（候选 {r['candidates']}）"
        log.info(msg)
        if task_id:
            D.log_task_finish(task_id, "succeeded", msg)
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("指数日线落库失败")
        if task_id:
            D.log_task_finish(task_id, "failed", f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
