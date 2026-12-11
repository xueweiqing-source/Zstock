#!/usr/bin/env python3
"""回测 worker：消费 `bt_runs` 里的 pending 任务并落库结果

    python worker.py                  # 常驻：轮询队列 + 内置定时调度（compose 里的 zstock-worker）
    python worker.py --once           # 处理当前队列里所有待办后退出（CI / 验收用，不起调度）
    python worker.py --max-jobs 3     # 最多处理 3 个任务后退出
    python worker.py --interval 2     # 空闲轮询间隔（秒，默认 3）

除回测队列外，本进程还承载**定时任务调度**（services/scheduler.py）：
原先调度写在宿主机 crontab，Windows/Docker Desktop 下无 cron 可用，pipeline /
主数据同步 / 日历同步 / 对账结算全部停摆（2026-12-11 实测：最新期号滞后 3 天、
1645 条预测 100% 未对账）。调度随 worker 常驻后即与部署形态解耦。
SF_SCHEDULER=0 可关闭（临时排查用）。

为什么用 MySQL 表当队列而不是 Redis：
    本项目全部状态已在 MySQL（bt_runs/bt_metrics/…），引一个 Redis 只为了一个队列，
    部署面、备份面、监控面全部要跟着加一套。`SELECT … FOR UPDATE SKIP LOCKED`
    （MySQL 8.0）已能保证多 worker 不抢同一条任务，够用。

三条可靠性约定：
1. **进度真实回写**：长任务（全池）会把 10–85% 按标的推进，前端看到的是百分比
   不是无限转圈；进度用节流写（默认每 2% 或 5 秒一次），避免刷爆 MySQL
2. **崩溃可自愈**：启动时把 `running` 且超时的任务重新排队（`requeue_stale_bt_runs`），
   否则一次 OOM 就会让任务永久卡在 running
3. **心跳可见**：每轮空闲都更新 `task_logs` 的心跳记录（`worker_heartbeat`），
   系统状态页据此判断 worker 是活着还是死了——"队列有任务但没人处理"必须能被看见
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import config as C  # noqa: E402
import db as D  # noqa: E402
from services.backtest_runner import execute  # noqa: E402
from services import scheduler as SCHED  # noqa: E402

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("worker")

PROGRESS_MIN_STEP = 2.0        # 进度至少涨 2% 才写库
PROGRESS_MIN_INTERVAL = 5.0    # 或距上次写库超过 5s
STALE_TIMEOUT_MIN = 30         # running 超过 30 分钟视为 worker 已死

_stop = False


def _on_signal(signum, frame):  # noqa: ARG001
    global _stop
    _stop = True
    log.info("收到信号 %s，处理完当前任务后退出", signum)


class _ProgressWriter:
    """节流进度写入：既能让前端看到进展，又不会把 MySQL 刷爆。"""

    def __init__(self, run_id: int):
        self.run_id = run_id
        self.last_pct = -1.0
        self.last_ts = 0.0

    def __call__(self, pct: float) -> None:
        pct = min(max(float(pct), 0.0), 99.0)   # 100 留给 finish
        now = time.time()
        if (pct - self.last_pct < PROGRESS_MIN_STEP
                and now - self.last_ts < PROGRESS_MIN_INTERVAL):
            return
        self.last_pct, self.last_ts = pct, now
        try:
            D.update_bt_progress(self.run_id, pct)
        except Exception as e:  # noqa: BLE001  进度写失败不该弄死任务
            log.warning("进度写入失败 run=%s: %s", self.run_id, e)


def heartbeat(status: str = "idle", message: str = "") -> None:
    """每轮写一条心跳到 task_logs（同一次运行复用同一 id，不让表无限膨胀）。"""
    global _hb_id
    try:
        if not _hb_id:
            _hb_id = D.log_task_start("worker_heartbeat", {"pid": os.getpid()})
            return
        with D.get_conn() as conn:
            D._exec(conn, """UPDATE task_logs
                SET finished_at=NOW(),
                    duration_sec=TIMESTAMPDIFF(MICROSECOND, started_at, NOW())/1000000,
                    status=%s, message=%s
                WHERE id=%s""", (status, message[:2000], _hb_id))
    except Exception as e:  # noqa: BLE001
        log.warning("心跳写入失败: %s", e)


_hb_id: Optional[int] = None


def run_one(run: dict) -> bool:
    """执行单个任务，成功返回 True。异常一律落到 bt_runs.error。"""
    run_id = int(run["id"])
    t0 = time.time()
    log.info("开始任务 #%s「%s」type=%s", run_id, run.get("name"), run.get("type"))
    task_id = None
    try:
        task_id = D.log_task_start("backtest_run", {"bt_run_id": run_id,
                                                   "name": run.get("name")})
    except Exception as e:  # noqa: BLE001
        log.warning("任务日志写入失败: %s", e)

    try:
        result = execute(run, progress=_ProgressWriter(run_id))
        counts = D.save_bt_result(run_id, result["metrics"], result["equity"],
                                  result["trades"], result["per_stock"])
        elapsed = time.time() - t0
        D.finish_bt_run(run_id, "succeeded", duration_sec=round(elapsed, 2))
        msg = (f"曲线 {counts['equity']} 点 / 交易 {counts['trades']} 笔 / "
               f"分标的 {counts['per_stock']} 只 / 耗时 {elapsed:.1f}s")
        log.info("任务 #%s 完成：%s", run_id, msg)
        if task_id:
            D.log_task_finish(task_id, "succeeded", msg)
        # 保留策略（PRD §9.2）：完成任务后修剪超量终态任务；失败不拦主流程
        try:
            pruned = D.prune_bt_runs(int(C.load_system_config()["bt_keep_runs"]))
            if pruned:
                log.info("回测保留策略：已清理 %d 条超量历史任务", pruned)
        except Exception as e:  # noqa: BLE001
            log.warning("回测保留清理跳过: %s", e)
        return True
    except Exception as e:  # noqa: BLE001
        elapsed = time.time() - t0
        err = f"{type(e).__name__}: {e}"
        log.exception("任务 #%s 失败：%s", run_id, err)
        try:
            D.finish_bt_run(run_id, "failed", error=err, duration_sec=round(elapsed, 2))
        except Exception as e2:  # noqa: BLE001
            log.error("失败状态也写不进去 run=%s: %s", run_id, e2)
        if task_id:
            D.log_task_finish(task_id, "failed", err)
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description="回测 worker")
    ap.add_argument("--once", action="store_true", help="把当前待办跑完后退出")
    ap.add_argument("--max-jobs", type=int, default=0, help="最多处理 N 个任务后退出")
    ap.add_argument("--interval", type=float, default=3.0, help="空闲轮询间隔（秒）")
    args = ap.parse_args()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    D.init_db()
    requeued = D.requeue_stale_bt_runs(STALE_TIMEOUT_MIN)
    if requeued:
        log.warning("启动自愈：%d 个卡住的任务已重新排队", requeued)
    log.info("worker 启动（pid=%s，interval=%.1fs，once=%s）",
             os.getpid(), args.interval, args.once)

    # 定时调度（2.0 整改 P0-2）：原先靠宿主机 crontab，Windows/Docker Desktop 环境下
    # 根本没有 cron，导致 pipeline / 主数据同步 / 日历同步/对账全部只能手动。
    # 现在随 worker 常驻；--once（CI/验收）模式不启动，避免跑用例时真的去拉外网。
    sched = None if args.once else SCHED.start()

    processed = 0
    idle_rounds = 0
    while not _stop:
        run = D.claim_next_bt_run()
        if not run:
            idle_rounds += 1
            if args.once:
                log.info("队列已空（--once 模式），退出")
                break
            if args.max_jobs and processed >= args.max_jobs:
                break
            if idle_rounds % 20 == 1:      # 心跳别打太勤，约每分钟一次
                heartbeat("running", f"空闲等待，已处理 {processed} 个任务")
            time.sleep(args.interval)
            continue
        idle_rounds = 0
        run_one(run)
        processed += 1
        heartbeat("running", f"已处理 {processed} 个任务")
        if args.max_jobs and processed >= args.max_jobs:
            log.info("已达 --max-jobs=%d，退出", args.max_jobs)
            break

    if sched:
        sched.stop()
    heartbeat("succeeded", f"worker 退出，累计处理 {processed} 个任务")
    log.info("worker 退出（累计处理 %d 个任务）", processed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
