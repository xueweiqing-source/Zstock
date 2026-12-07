#!/usr/bin/env python3
"""Zstock 1.x → 2.0 数据库迁移（仅 MySQL，幂等）

用法：
    # 全新库（不存在任何表）→ 一次建齐
    python deploy/migrate_2_0.py

    # 1.x 已有库 → 平滑升级（只加表/加列/加索引，不删列、不改类型）
    python deploy/migrate_2_0.py

    # 只看会做什么，不真正执行
    python deploy/migrate_2_0.py --dry-run

    # 强制要求 1.x 库已存在（防止误对空库执行）
    python deploy/migrate_2_0.py --expect-existing

连接参数取环境变量（与 db.py 一致）：
    DB_HOST（必填，为空则拒绝执行）  DB_PORT  DB_USER  DB_PASSWORD  DB_NAME

核心逻辑在 `db_schema.ensure_schema()`，与 `db.init_db()` 共用同一实现，
保证"应用启动建表"与"CLI 迁移"行为完全一致。本脚本只负责 CLI、校验与种子数据。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db_schema  # noqa: E402


def connect():
    host = os.environ.get("DB_HOST", "").strip()
    if not host:
        print("[错误] 未设置 DB_HOST。本脚本仅支持 MySQL（2.0 已移除 SQLite 后端）。")
        print("       示例：DB_HOST=127.0.0.1 DB_USER=zstock DB_PASSWORD=xxx DB_NAME=zstock \\")
        print("             python deploy/migrate_2_0.py")
        sys.exit(2)
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError:
        print("[错误] 缺少 pymysql，请先 pip install pymysql")
        sys.exit(2)

    return pymysql.connect(
        host=host,
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ.get("DB_USER", "zstock"),
        password=os.environ.get("DB_PASSWORD", ""),
        database=os.environ.get("DB_NAME", "zstock"),
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=10,
    )


def verify(conn) -> None:
    """迁移后核对：打印表清单与关键列"""
    cur = conn.cursor()
    tables = sorted(db_schema.existing_tables(cur))
    print(f"\n[核对] 当前库共 {len(tables)} 张表：")
    for t in tables:
        cols = db_schema.existing_columns(cur, t)
        idx = db_schema.existing_indexes(cur, t)
        print(f"   - {t:<22} {len(cols):>3} 列  {len(idx):>2} 索引")

    print("\n[核对] 2.0 关键列：")
    checks = [
        ("predictions", "target_date"), ("predictions", "confidence_score"),
        ("predictions", "run_type"), ("runs", "is_trading_day"),
        ("runs", "skipped_reason"), ("news_items", "region"),
        ("news_items", "hash"), ("news_items", "rank"), ("news_items", "fetched_at"),
    ]
    missing = []
    for t, c in checks:
        ok = c in db_schema.existing_columns(cur, t)
        print(f"   {'✓' if ok else '✗'} {t}.{c}")
        if not ok:
            missing.append(f"{t}.{c}")

    print("\n[核对] 默认自选分组（应用层依赖，缺失则首次启动自动补建）：")
    cur.execute("SELECT id, name, is_default FROM watch_groups WHERE is_default=1")
    rows = cur.fetchall()
    if rows:
        for r in rows:
            print(f"   ✓ id={r['id']} name={r['name']} is_default={r['is_default']}")
    else:
        print("   - 尚无默认分组（首次启动时由应用层创建）")

    if missing:
        print(f"\n[警告] 缺失关键列：{missing}")


def seed_default_group(conn, dry_run: bool) -> None:
    """确保存在默认自选分组（PRD §6.2.2：标的至少属于一个分组）"""
    cur = conn.cursor()
    try:
        cur.execute("SELECT id FROM watch_groups WHERE is_default=1 LIMIT 1")
        if cur.fetchone():
            return
        if dry_run:
            print("   [dry-run] 将创建默认自选分组「我的自选」")
            return
        cur.execute(
            "INSERT INTO watch_groups (name, sort_order, is_default) VALUES (%s, %s, 1)",
            ("我的自选", 0))
        conn.commit()
        print("   已创建默认自选分组「我的自选」")
    except Exception as e:
        print(f"   [警告] 创建默认分组失败（可忽略，首次启动会重试）：{e}")


def main():
    ap = argparse.ArgumentParser(description="Zstock 1.x → 2.0 数据库迁移（MySQL，幂等）")
    ap.add_argument("--dry-run", action="store_true", help="只打印将执行的操作，不落库")
    ap.add_argument("--expect-existing", action="store_true",
                    help="要求目标库已存在 1.x 表，否则中止（防止误对空库执行）")
    ap.add_argument("--schema", default=str(db_schema.SCHEMA_FILE), help="schema 文件路径")
    args = ap.parse_args()

    schema_path = Path(args.schema)
    sections = db_schema.parse_schema(schema_path)

    print("=" * 72)
    print("Zstock 2.0 数据库迁移" + ("  [DRY-RUN]" if args.dry_run else ""))
    print("=" * 72)
    print(f"schema : {schema_path}")
    print(f"目标库 : {os.environ.get('DB_HOST', '(未设置)')}:"
          f"{os.environ.get('DB_PORT', '3306')}/{os.environ.get('DB_NAME', 'zstock')}")
    print(f"解析到 : tables={len(sections.get('tables', []))} "
          f"alter_columns={len(sections.get('alter_columns', []))} "
          f"indexes={len(sections.get('indexes', []))}")

    conn = connect()
    try:
        cur = conn.cursor()
        before = db_schema.existing_tables(cur)
        legacy_hit = before & db_schema.LEGACY_TABLES

        if args.expect_existing and not legacy_hit:
            print(f"\n[错误] --expect-existing 要求库中已存在 1.x 表，实际只发现：{sorted(before) or '空库'}")
            sys.exit(3)

        if legacy_hit:
            print(f"\n[模式] 检测到 1.x 库（{len(legacy_hit)}/{len(db_schema.LEGACY_TABLES)} 张遗留表）→ 平滑升级")
        else:
            print("\n[模式] 空库 → 全新建库")

        st = db_schema.ensure_schema(conn, dry_run=args.dry_run, sections=sections)

        print("\n" + "-" * 72)
        print(f"建表   : 新建 {len(st.tables_created)}  跳过(已存在) {len(st.tables_skipped)}")
        if st.tables_created:
            print(f"         {', '.join(st.tables_created)}")
        print(f"加列   : 新增 {len(st.columns_added)}  跳过 {len(st.columns_skipped)}")
        for c in st.columns_added:
            print(f"         + {c}")
        print(f"加索引 : 新增 {len(st.indexes_added)}  跳过 {len(st.indexes_skipped)}")
        for i in st.indexes_added:
            print(f"         + {i}")

        if not st.ok:
            print(f"\n[失败 {len(st.failed)} 项]")
            for what, err in st.failed:
                print(f"   ✗ {what}\n       {err}")
            conn.rollback()
            print("\n已回滚，请修正后重跑（脚本幂等，可安全重试）。")
            sys.exit(1)

        print("\n[种子] 默认自选分组")
        seed_default_group(conn, args.dry_run)

        if not args.dry_run:
            verify(conn)

        print("\n" + "=" * 72)
        print("迁移完成。" if not args.dry_run else "Dry-run 结束，未做任何修改。")
        print("可重复执行本脚本验证幂等性。")
        print("=" * 72)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
