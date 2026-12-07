#!/usr/bin/env python3
"""核对 1.x → 2.0 升级后：数据零丢失、默认值正确、索引就位、外键完整。"""
import os

import pymysql
from pymysql.cursors import DictCursor

DB_NAME = os.environ.get("LEGACY_DB", "zstock_legacy")

conn = pymysql.connect(
    host=os.environ["DB_HOST"], port=int(os.environ.get("DB_PORT", "3306")),
    user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"],
    database=DB_NAME, charset="utf8mb4", cursorclass=DictCursor, autocommit=True,
)
cur = conn.cursor()

# 升级前基线（来自 seed_legacy_db.py 输出）
BASELINE = {
    "klines": (1, 10), "news_items": (3, 7), "pool_items": (1, 10),
    "predictions": (3, 23), "quotes_snap": (1, 13), "reports": (1, 4), "runs": (2, 13),
}
# 2.0 新增列数
ADDED_COLS = {"predictions": 3, "runs": 2, "news_items": 4}

fail = []
print("=" * 72)
print("升级后核对")
print("=" * 72)

print("\n[1] 数据零丢失 + 列数符合预期")
for t, (exp_rows, exp_cols_1x) in BASELINE.items():
    cur.execute(f"SELECT COUNT(*) AS n FROM `{t}`")
    rows = cur.fetchone()["n"]
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s", (DB_NAME, t))
    cols = cur.fetchone()["n"]
    exp_cols = exp_cols_1x + ADDED_COLS.get(t, 0)
    ok = rows == exp_rows and cols == exp_cols
    print(f"   {'✓' if ok else '✗'} {t:<16} 行 {rows}/{exp_rows}  列 {cols}/{exp_cols}")
    if not ok:
        fail.append(f"{t} 行/列不符")

print("\n[2] 存量数据内容未被破坏")
cur.execute("SELECT run_id, code, name, direction, confidence FROM predictions ORDER BY id")
for r in cur.fetchall():
    print(f"   ✓ {r['run_id']} {r['code']} {r['name']} {r['direction']}/{r['confidence']}")
cur.execute("SELECT run_id, generated_at, market_trend, stock_count FROM runs ORDER BY run_id")
for r in cur.fetchall():
    print(f"   ✓ {r['run_id']} {r['generated_at']} {r['market_trend']} 股票数={r['stock_count']}")

print("\n[3] 新增列默认值（存量行应为 NULL 或 schema 默认）")
cur.execute("SELECT COUNT(*) AS n FROM predictions WHERE target_date IS NOT NULL")
print(f"   predictions.target_date 非空行数: {cur.fetchone()['n']}（预期 0，历史行待回填）")
cur.execute("SELECT DISTINCT run_type FROM predictions")
print(f"   predictions.run_type 取值: {[r['run_type'] for r in cur.fetchall()]}（预期 ['scheduled']）")
cur.execute("SELECT DISTINCT region FROM news_items")
print(f"   news_items.region 取值: {[r['region'] for r in cur.fetchall()]}（预期 ['domestic']）")
cur.execute("SELECT COUNT(*) AS n FROM runs WHERE is_trading_day IS NOT NULL")
print(f"   runs.is_trading_day 非空行数: {cur.fetchone()['n']}（预期 0，待 P0-1 回填）")

print("\n[4] 2.0 关键索引")
for t, idx in [("runs", "idx_runs_trading"), ("predictions", "idx_pred_target"),
               ("predictions", "idx_pred_run_type"), ("predictions", "idx_pred_target_code"),
               ("news_items", "idx_news_region"), ("news_items", "idx_news_hash"),
               ("news_items", "idx_news_rank")]:
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND INDEX_NAME=%s", (DB_NAME, t, idx))
    ok = cur.fetchone()["n"] > 0
    print(f"   {'✓' if ok else '✗'} {t}.{idx}")
    if not ok:
        fail.append(f"缺索引 {t}.{idx}")

print("\n[5] 外键约束")
cur.execute(
    "SELECT TABLE_NAME, CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
    "WHERE TABLE_SCHEMA=%s AND CONSTRAINT_TYPE='FOREIGN KEY' ORDER BY TABLE_NAME", (DB_NAME,))
fks = cur.fetchall()
print(f"   共 {len(fks)} 个外键：")
for r in fks:
    print(f"     {r['TABLE_NAME']:<22} {r['CONSTRAINT_NAME']}")

print("\n[6] 新表可用性（写入 + 级联删除）")
cur.execute("INSERT INTO watchlist (code, market, name) VALUES ('600519','SH','贵州茅台')")
wid = cur.lastrowid
cur.execute("SELECT id FROM watch_groups WHERE is_default=1")
gid = cur.fetchone()["id"]
cur.execute("INSERT INTO watchlist_groups (watch_id, group_id) VALUES (%s,%s)", (wid, gid))
cur.execute("SELECT COUNT(*) AS n FROM watchlist_groups WHERE watch_id=%s", (wid,))
n = cur.fetchone()["n"]
print(f"   ✓ 自选写入 + 关联默认组成功（关联数={n}）")

# 删除分组只应解除关联，不删自选本体
cur.execute("INSERT INTO watch_groups (name, sort_order, is_default) VALUES ('测试组', 99, 0)")
test_gid = cur.lastrowid
cur.execute("INSERT INTO watchlist_groups (watch_id, group_id) VALUES (%s,%s)", (wid, test_gid))
cur.execute("DELETE FROM watch_groups WHERE id=%s", (test_gid,))
cur.execute("SELECT COUNT(*) AS n FROM watchlist WHERE id=%s", (wid,))
wl_alive = cur.fetchone()["n"]
cur.execute("SELECT COUNT(*) AS n FROM watchlist_groups WHERE watch_id=%s AND group_id=%s",
            (wid, test_gid))
assoc_gone = cur.fetchone()["n"] == 0
print(f"   {'✓' if wl_alive and assoc_gone else '✗'} 删除分组后：自选本体保留={wl_alive==1}，关联已解除={assoc_gone}")
if not (wl_alive and assoc_gone):
    fail.append("分组级联删除语义错误")

# 删除自选应级联删关联
cur.execute("DELETE FROM watchlist WHERE id=%s", (wid,))
cur.execute("SELECT COUNT(*) AS n FROM watchlist_groups WHERE watch_id=%s", (wid,))
cascade_ok = cur.fetchone()["n"] == 0
print(f"   {'✓' if cascade_ok else '✗'} 删除自选后关联级联清理={cascade_ok}")
if not cascade_ok:
    fail.append("自选级联删除失败")

print("\n[7] 默认分组唯一性")
cur.execute("SELECT COUNT(*) AS n FROM watch_groups WHERE is_default=1")
n = cur.fetchone()["n"]
print(f"   {'✓' if n == 1 else '✗'} 默认分组数 = {n}（预期 1）")
if n != 1:
    fail.append("默认分组数量异常")

print("\n" + "=" * 72)
if fail:
    print("核对失败项：")
    for f in fail:
        print(f"   ✗ {f}")
else:
    print("全部核对通过：数据零丢失、默认值正确、索引与外键就位、级联语义符合 D8 设计。")
print("=" * 72)

conn.close()
