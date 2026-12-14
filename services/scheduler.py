"""定时任务调度（2.0 整改 P0-2，替代宿主机 crontab）

**为什么要迁进容器**：原方案把 4 条定时任务写在 `deploy/install-docker.sh` 的宿主机
crontab 里，而本机是 Windows + Docker Desktop —— **根本没有 cron**。后果是 2026-12-11
实测时最新预测期号还停在 3 天前、`pipeline` 只有 8 条手动记录、1645 条预测 100% 未对账。
PRD §14 Q11 的决策本来就是「容器内 worker 服务」，此前实现退回了宿主机 cron。

**设计要点**

1. **单实例**：只在 `worker` 进程里跑（worker 已是单容器单进程）。web 侧不调度，
   避免 gunicorn 重启/多 worker 造成重复触发。
2. **时刻可配**：读 `config.load_system_config()` 的 `sched_*`，页面改完下一轮生效即
   无需重启（§9.2 的「pipeline 执行时间」「主数据同步时间」终于成为真实配置项）。
3. **幂等**：以 `task_logs` 里同名任务的最近启动时间为准 —— 只要该任务在**本次到期
   时刻之后**已经启动过，就不重复跑。所以 worker 重启、容器重建都不会重跑当天任务。
4. **补跑窗口**：错过的时刻在 `CATCH_UP_MINUTES`（默认 180 分钟）内允许补跑，
   超过就放弃（例：半夜 03:00 重启容器，不该把前一天 18:30 的回补任务重新拉起来）。
5. **不重入**：同名任务正在跑（task_logs 有 running 且未超时）时跳过，绝不会出现
   两个 pipeline 同时写 predictions。
6. **失败可见**：每次执行都写 `task_logs`（succeeded/failed + 输出尾部），
   系统状态页直接能看到，不用登服务器翻日志。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import config as C
import db as D

log = logging.getLogger("scheduler")

ROOT = Path(__file__).resolve().parent.parent

TICK_SECONDS = 15            # 检查频率（分钟级任务，15s 足够且开销可忽略）
CATCH_UP_MINUTES = 180       # 错过多久之内还补跑
STALE_RUNNING_MINUTES = 180  # task_logs 里 running 超过这个时长视为已死，允许重跑

# 任务表：key = config 里的时刻键；log_name = 写 task_logs 的名字（与任务状态页对齐）
JOBS: List[Dict[str, Any]] = [
    {"key": "sched_pool_sync", "log_name": "sync_stock_master", "weekly": False,
     "argv": ["deploy/sync_stock_master.py", "--markets", "A,HK,US"],
     "timeout": 3600, "desc": "全量个股主数据同步"},
    {"key": "sched_calendar", "log_name": "sync_calendar", "weekly": True,
     "argv": ["deploy/sync_calendar.py"], "timeout": 1800, "desc": "交易日历同步"},
    {"key": "sched_settle", "log_name": "settle", "weekly": False,
     "argv": ["-m", "services.settle"], "timeout": 1800, "desc": "预测对账结算"},
    {"key": "sched_index_daily", "log_name": "sync_index_daily", "weekly": False,
     "argv": ["deploy/sync_index_daily.py"], "timeout": 1800, "desc": "指数日线落库"},
    {"key": "sched_backfill", "log_name": "backfill_klines", "weekly": False,
     "argv": ["deploy/backfill_klines.py", "--auto"], "timeout": 7200, "desc": "K 线回补"},
    {"key": "sched_pipeline", "log_name": "pipeline", "weekly": False,
     "argv": ["run_pipeline.py"], "timeout": 7200, "desc": "分析流水线"},
    # 烟蒂股筛选（deploy/value_screen.py）不进调度：2026-12-13 起只由页面「立即重跑」手动触发
]

_running: Dict[str, bool] = {}
_running_lock = threading.Lock()


def _parse_hhmm(v: str) -> Optional[tuple]:
    try:
        hh, mm = str(v).split(":")
        return int(hh), int(mm)
    except (ValueError, AttributeError):
        return None


def _due_datetime(job: Dict[str, Any], cfg: Dict[str, Any],
                  now: datetime) -> Optional[datetime]:
    """最近一个「已到期且仍在补跑窗口内」的执行时刻；无需执行返回 None。"""
    hm = _parse_hhmm(cfg.get(job["key"]) or "")
    if not hm:
        return None
    if job.get("weekly"):
        wd = int(cfg.get("sched_calendar_weekday", 6))
        # 本周目标日（含今天）；若今天还没到点，退回上周同一天
        delta = (now.weekday() - wd) % 7
        cand = (now - timedelta(days=delta)).replace(hour=hm[0], minute=hm[1],
                                                     second=0, microsecond=0)
        if cand > now:
            cand -= timedelta(days=7)
        # 周任务补跑窗口放宽到 24h（服务器周中停机是常态，但也不该拖一周才跑）
        window = timedelta(hours=24)
    else:
        cand = now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
        if cand > now:
            cand -= timedelta(days=1)      # 允许把"昨夜该跑但没跑"的任务补上
        window = timedelta(minutes=CATCH_UP_MINUTES)
    return cand if now - cand <= window else None


def _already_ran(log_name: str, due: datetime, now: datetime) -> bool:
    """该任务在本次到期时刻之后是否已经启动过（含手动触发）。

    `seconds_since_last_task` 走 task_logs 索引，重启不丢，比内存标记可靠。
    """
    age = D.seconds_since_last_task([log_name], 8 * 24 * 3600).get(log_name)
    if age is None:
        return False
    return age < (now - due).total_seconds()


def _is_running(log_name: str) -> bool:
    with _running_lock:
        if _running.get(log_name):
            return True
    try:
        logs = D.list_task_logs(log_name, 1)
    except Exception:  # noqa: BLE001  DB 抖动不该让调度停摆
        return False
    if not logs:
        return False
    row = logs[0]
    if row.get("status") != "running":
        return False
    started = row.get("started_at")
    if not started:
        return False
    try:
        age_min = (C.now_bj() - started).total_seconds() / 60
    except TypeError:
        return False
    return age_min < STALE_RUNNING_MINUTES


def _last_log_id(name: str) -> int:
    """该任务名最近一条 task_logs 的 id（0 = 没有记录）。"""
    try:
        logs = D.list_task_logs(name, 1)
    except Exception:  # noqa: BLE001
        return 0
    return int(logs[0]["id"]) if logs else 0


def _finish_stale_running(name: str, msg: str) -> None:
    """把脚本留下的 running 记录收尾（进程被超时杀掉时脚本来不及写 finish）。"""
    try:
        logs = D.list_task_logs(name, 1)
        if logs and logs[0].get("status") == "running":
            D.log_task_finish(int(logs[0]["id"]), "failed", msg)
    except Exception as e:  # noqa: BLE001
        log.warning("收尾 running 记录失败 %s: %s", name, e)


def _execute(job: Dict[str, Any]) -> None:
    """在后台线程里跑一个任务。

    **本函数刻意不写自己的 task_logs 记录**：pipeline / sync_calendar /
    sync_stock_master / settle / sync_index_daily 这些脚本内部都会写（它们也可能是
    手动直接执行的），调度器再记一条就会出现"同一次执行两条 running"的重复账
    （2026-12-11 实测：id 97、98 同时 running，任务状态页看起来像跑了两遍）。
    调度器只负责**监督**：脚本自己没留痕（崩溃/被杀）时补一条，超时时把 running 收尾。
    """
    name = job["log_name"]
    argv = [sys.executable] + job["argv"]
    script = ROOT / job["argv"][0] if job["argv"][0].endswith(".py") else None
    if script is not None and not script.exists():
        # 脚本尚未落地（分阶段上线时会出现）→ 安静跳过，不让调度线程反复报错刷屏
        log.debug("调度跳过 %s：脚本不存在 %s", name, script)
        return
    with _running_lock:
        _running[name] = True
    t0 = time.time()
    prev_id = _last_log_id(name)
    try:
        log.info("调度启动 %s（%s）", job["desc"], " ".join(argv))
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=job.get("timeout", 3600), cwd=str(ROOT))
        ok = proc.returncode == 0
        body = (proc.stderr or "") if not ok else ""
        body = body or (proc.stdout or "")
        if not ok and proc.stdout and proc.stderr:
            body = proc.stdout + "\n--- stderr ---\n" + proc.stderr
        elapsed = time.time() - t0
        if _last_log_id(name) == prev_id:
            # 脚本完全没留痕（早退/崩溃在 log_task_start 之前）→ 调度器补记
            tid = D.log_task_start(name, {"source": "scheduler", "cmd": " ".join(argv)})
            D.log_task_finish(tid, "succeeded" if ok else "failed",
                              f"exit={proc.returncode} 耗时 {elapsed:.1f}s\n{body[-1000:]}")
        elif not ok:
            log.warning("调度任务失败 %s exit=%s：%s", name, proc.returncode, body[-300:])
        log.info("调度完成 %s：exit=%s 耗时 %.1fs", job["desc"], proc.returncode, elapsed)
    except subprocess.TimeoutExpired:
        msg = f"调度超时（>{job.get('timeout')}s）已终止"
        _finish_stale_running(name, msg)
        if _last_log_id(name) == prev_id:
            tid = D.log_task_start(name, {"source": "scheduler", "cmd": " ".join(argv)})
            D.log_task_finish(tid, "failed", msg)
        log.error("调度超时 %s", job["desc"])
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        _finish_stale_running(name, msg)
        if _last_log_id(name) == prev_id:
            try:
                tid = D.log_task_start(name, {"source": "scheduler", "cmd": " ".join(argv)})
                D.log_task_finish(tid, "failed", msg)
            except Exception:  # noqa: BLE001
                pass
        log.exception("调度失败 %s", job["desc"])
    finally:
        with _running_lock:
            _running[name] = False


def tick(now: Optional[datetime] = None, dry_run: bool = False) -> List[str]:
    """检查一轮。返回本轮触发的任务名（dry_run 时只报告不执行，供验收脚本用）。"""
    now = now or C.now_bj()
    try:
        cfg = C.load_system_config()
    except Exception as e:  # noqa: BLE001
        log.warning("读系统配置失败，本轮跳过：%s", e)
        return []
    if not cfg.get("sched_enabled", True):
        return []

    fired = []
    for job in JOBS:
        due = _due_datetime(job, cfg, now)
        if due is None:
            continue
        name = job["log_name"]
        if _already_ran(name, due, now):
            continue
        if _is_running(name):
            log.info("调度跳过 %s：上一轮还在跑", name)
            continue
        fired.append(name)
        log.info("调度触发 %s（到期 %s，现在 %s）", name,
                 due.strftime("%m-%d %H:%M"), now.strftime("%m-%d %H:%M"))
        if dry_run:
            continue
        threading.Thread(target=_execute, args=(job,), daemon=True,
                         name=f"sched-{name}").start()
    return fired


class SchedulerThread(threading.Thread):
    """常驻调度线程（worker 启动时拉起）。"""

    def __init__(self, tick_seconds: int = TICK_SECONDS):
        super().__init__(daemon=True, name="scheduler")
        self.tick_seconds = tick_seconds
        self._stop = False

    def run(self) -> None:
        cfg = C.load_system_config()
        log.info("调度线程启动（每 %ss 检查一次，总开关=%s）",
                 self.tick_seconds, "开" if cfg.get("sched_enabled", True) else "关")
        for key, (label, _note) in C.SCHEDULE_LABELS.items():
            log.info("  · %s：%s", label, cfg.get(key))
        while not self._stop:
            try:
                tick()
            except Exception:  # noqa: BLE001  单轮异常不能让调度线程死掉
                log.exception("调度轮询异常")
            for _ in range(int(self.tick_seconds)):
                if self._stop:
                    break
                time.sleep(1)

    def stop(self) -> None:
        self._stop = True


def start() -> Optional[SchedulerThread]:
    """worker 侧调用。SF_SCHEDULER=0 可关（验收脚本 / 临时排查用）。"""
    if os.environ.get("SF_SCHEDULER", "1") == "0":
        log.info("SF_SCHEDULER=0，调度线程不启动")
        return None
    t = SchedulerThread()
    t.start()
    return t


if __name__ == "__main__":
    # 手动检查一轮（不执行任务时加 --dry-run，可以看到"现在谁会触发"）
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    print("本轮触发：", tick(dry_run="--dry-run" in sys.argv) or "无")
