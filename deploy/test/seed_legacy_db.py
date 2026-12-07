#!/usr/bin/env python3
"""构造一个真实的 1.x 库（用 db.py 里原样的 SCHEMA_MYSQL），用于验证平滑升级。

步骤：建库 → 执行 1.x DDL → 插入测试数据 → 打印升级前基线。
之后由 migrate_2_0.py 对该库执行迁移，再由 verify_upgrade.py 核对。
"""
import os
import sys
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor

ROOT = Path(__file__).resolve().parent.parent.parent
DB_NAME = os.environ.get("LEGACY_DB", "zstock_legacy")

conn = pymysql.connect(
    host=os.environ["DB_HOST"], port=int(os.environ.get("DB_PORT", "3306")),
    user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"],
    charset="utf8mb4", cursorclass=DictCursor, autocommit=True,
)
cur = conn.cursor()

cur.execute(f"DROP DATABASE IF EXISTS `{DB_NAME}`")
cur.execute(f"CREATE DATABASE `{DB_NAME}` DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci")
cur.execute(f"USE `{DB_NAME}`")
print(f"[准备] 已重建库 {DB_NAME}")

# ---- 读取 1.x schema 历史快照（db.py 里的 SCHEMA_MYSQL 已在 2.0 删除）----
snap = Path(__file__).resolve().parent / "schema_1x_snapshot.sql"
if not snap.exists():
    print(f"[错误] 找不到 1.x schema 快照: {snap}")
    sys.exit(2)
schema_1x = snap.read_text(encoding="utf-8")

stmts = [s.strip() for s in schema_1x.split(";") if s.strip()]
for s in stmts:
    cur.execute(s)
print(f"[准备] 已执行 1.x DDL（{snap.name}），{len(stmts)} 条语句")

cur.execute("SHOW TABLES")
tables = sorted(r[next(iter(r))] for r in cur.fetchall())
print(f"[准备] 1.x 表清单（{len(tables)} 张）：{', '.join(tables)}")

# ---- 插入测试数据 ----
cur.execute(
    "INSERT INTO runs (run_id, generated_at, weekday, news_window, market_trend, "
    "market_score, sentiment_score, sentiment_label, news_count, stock_count) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    ("20261205-2200", "2026-12-05 22:00:00", "Saturday", "12-05 18:00~12-05 22:00",
     "震荡", 52.5, 48.0, "中性", 36, 100))
cur.execute(
    "INSERT INTO runs (run_id, generated_at, weekday, market_trend, market_score, "
    "sentiment_score, sentiment_label, news_count, stock_count) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    ("20261204-2200", "2026-12-04 22:00:00", "Friday", "看涨", 61.2, 55.0, "偏多", 42, 100))

for i, (code, name, direction) in enumerate([
    ("600519", "贵州茅台", "看涨"), ("000858", "五粮液", "震荡"), ("300750", "宁德时代", "看跌")
]):
    cur.execute(
        "INSERT INTO predictions (run_id, code, market, name, direction, confidence, "
        "composite_score, price_at_pred, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        ("20261205-2200", code, "SH" if code.startswith("6") else "SZ",
         name, direction, "中", 60.0 + i * 5, 100.0 + i, "2026-12-05 22:00:00"))

for i in range(3):
    cur.execute(
        "INSERT INTO news_items (run_id, news_time, title, summary, url, source) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        ("20261205-2200", f"2026-12-05 21:{10 + i * 15}:00",
         f"测试新闻标题 {i + 1}", "摘要内容", f"https://example.com/news/{i}", "东方财富"))

cur.execute(
    "INSERT INTO pool_items (run_id, code, market, name, `rank`, sources, fetched_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
    ("20261205-2200", "600519", "SH", "贵州茅台", 1, "东财人气榜", "2026-12-05 22:00:00"))

cur.execute(
    "INSERT INTO quotes_snap (run_id, code, market, price, change_pct, pe_ttm, pb) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
    ("20261205-2200", "600519", "SH", 1520.5, 1.25, 22.3, 8.1))

cur.execute(
    "INSERT INTO klines (code, market, `date`, open, high, low, close, volume, fq_type, updated_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    ("600519", "SH", "2026-12-05", 1510.0, 1525.0, 1505.0, 1520.5, 123456.0, "hfq",
     "2026-12-05 22:00:00"))

cur.execute("INSERT INTO reports (run_id, html, json_data, created_at) VALUES (%s,%s,%s,%s)",
            ("20261205-2200", "<html>报告</html>", '{"ok":true}', "2026-12-05 22:00:00"))

# ---- 升级前基线 ----
print("\n[基线] 升级前各表行数：")
for t in tables:
    cur.execute(f"SELECT COUNT(*) AS n FROM `{t}`")
    n = cur.fetchone()["n"]
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (DB_NAME, t))
    cols = cur.fetchone()["n"]
    print(f"   {t:<16} {n:>4} 行  {cols:>3} 列")

print("\n[基线] predictions 列：")
cur.execute("SHOW COLUMNS FROM predictions")
print("   " + ", ".join(r["Field"] for r in cur.fetchall()))

conn.close()
print("\n[准备] 完成。现在可对该库执行 migrate_2_0.py")
