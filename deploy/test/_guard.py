"""验收脚本的库名守卫（fail-closed）

为什么要有这个：
    `verify_db_rewrite.py` / `verify_p0_1_guard.py` / `verify_session.py` 为了
    "可重复执行"，开头会 `DELETE FROM` 业务表（**无 WHERE**）。这在空库上没问题，
    但一旦 `DB_NAME` 指向真实库，**跑一次验收 = 清一次数据**。

    2026-12-08 实测踩到了：pipeline 刚写入的 124 条预测、30529 行 K 线、
    54 条快讯，被随后的一轮验收脚本清得只剩测试夹具
    （`runs` 表只剩 verify 造的期号 `20991231_235900`）。

规则：
    `DB_NAME` 必须**明显是测试库**（名称里含 `test`，如 `zstock_test`），
    否则直接退出，不做任何删除。
    确实要在全新空库 / 已确认的库上跑，显式设：
        SF_TEST_ALLOW_PROD=1

用法（推荐每次都新建/复用一个独立测试库）：
    docker compose exec -e DB_NAME=zstock_test web python deploy/test/verify_db_rewrite.py
"""
from __future__ import annotations

import os
import sys


def require_test_db(script: str = "") -> None:
    """非测试库一律拒绝运行。必须在任何 DELETE 之前调用。"""
    db_name = (os.environ.get("DB_NAME") or "").strip()
    where = f"{script} " if script else ""

    if not db_name:
        print(f"[拒绝] {where}未设置 DB_NAME，无法判断是测试库还是业务库。")
        print("       请显式指定测试库：-e DB_NAME=zstock_test")
        sys.exit(2)

    if "test" in db_name.lower():
        return

    if os.environ.get("SF_TEST_ALLOW_PROD") == "1":
        print("!" * 72)
        print(f"[警告] {where}将对非测试库 `{db_name}` 执行 DELETE FROM（整表清空）。")
        print("       已按 SF_TEST_ALLOW_PROD=1 放行，5 秒内 Ctrl-C 可中止。")
        print("!" * 72)
        import time
        time.sleep(5)
        return

    print(f"[拒绝] {where}目标库 `{db_name}` 不像测试库，脚本会清空业务表，已中止。")
    print()
    print("  这个脚本开头会无条件 `DELETE FROM` 以下表（无 WHERE）：")
    print("    news_items / quotes_snap / predictions / pool_items / reports /")
    print("    runs / task_logs / market_calendar（部分脚本还含 klines / stock_master）")
    print()
    print("  正确做法：用独立测试库跑验收")
    print("    docker compose exec mysql mysql -uroot -p\"$MYSQL_ROOT_PASSWORD\" -e \\")
    print("      \"CREATE DATABASE IF NOT EXISTS zstock_test CHARACTER SET utf8mb4;\"")
    print("    docker compose exec -e DB_NAME=zstock_test web python " + (script or "deploy/test/xxx.py"))
    print()
    print("  确认当前库确实是可清空的（如全新空库），显式放行：")
    print("    SF_TEST_ALLOW_PROD=1 DB_NAME=" + db_name + " python " + (script or "deploy/test/xxx.py"))
    sys.exit(2)
