"""Schema 单一源加载与幂等执行

`deploy/schema/schema_2_0.sql` 是数据库结构的**唯一**定义来源，本模块是它的
唯一执行实现，两个调用方共用：
- `db.init_db()`          —— 应用启动时确保表结构就位
- `deploy/migrate_2_0.py` —— CLI 迁移（带 dry-run / 校验 / 种子数据）

为什么需要探测：MySQL 8.0 **不支持** `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
与 `CREATE INDEX IF NOT EXISTS`（那是 MariaDB 语法），直接执行会报错，
所以这两类语句必须先查 information_schema 再决定是否执行。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parent
SCHEMA_FILE = ROOT / "deploy" / "schema" / "schema_2_0.sql"

SECTION_RE = re.compile(r"^--\s*@section:\s*(\w+)\s*$")
CREATE_TABLE_RE = re.compile(
    r"^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?", re.IGNORECASE)
ALTER_ADD_COL_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+`?(\w+)`?\s+ADD\s+COLUMN\s+`?(\w+)`?", re.IGNORECASE)
CREATE_INDEX_RE = re.compile(
    r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+`?(\w+)`?\s+ON\s+`?(\w+)`?", re.IGNORECASE)

# 1.x 的 7 张遗留表（用于判断目标库是"全新"还是"升级"）
LEGACY_TABLES = {"runs", "reports", "pool_items", "predictions",
                 "quotes_snap", "news_items", "klines"}


def _strip_leading_comments(stmt: str) -> str:
    """剥掉语句开头的空行与 `--` 注释行，使正则能用 match 从 CREATE/ALTER 起步。

    语句**内部**的注释保持原样（MySQL 允许）。
    约束：schema 文件里 COMMENT 文本与注释中不得出现分号，否则按分号切分会错位。
    """
    lines = stmt.splitlines()
    while lines and (not lines[0].strip() or lines[0].strip().startswith("--")):
        lines.pop(0)
    return "\n".join(lines)


def parse_schema(path: Path = SCHEMA_FILE) -> Dict[str, List[str]]:
    """按 `-- @section: xxx` 切分，返回 {section: [sql, ...]}（已剥前导注释）"""
    if not path.exists():
        raise FileNotFoundError(f"schema 文件不存在: {path}")

    text = path.read_text(encoding="utf-8")
    sections: Dict[str, List[str]] = {}
    current = "preamble"
    buf: List[str] = []

    def flush():
        if not buf:
            return
        raw = "\n".join(buf)
        for stmt in raw.split(";"):
            stmt = _strip_leading_comments(stmt.strip())
            if not stmt:
                continue
            if re.match(r"^(CREATE|ALTER)\b", stmt, re.IGNORECASE):
                sections.setdefault(current, []).append(stmt + ";")
        buf.clear()

    for line in text.splitlines():
        m = SECTION_RE.match(line.strip())
        if m:
            flush()
            current = m.group(1)
            continue
        buf.append(line)
    flush()
    return sections


# ============================================================
# 元数据探测
# ============================================================

def existing_tables(cur) -> Set[str]:
    cur.execute(
        "SELECT TABLE_NAME FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE='BASE TABLE'")
    return {r["TABLE_NAME"] for r in cur.fetchall()}


def existing_columns(cur, table: str) -> Set[str]:
    cur.execute(
        "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,))
    return {r["COLUMN_NAME"] for r in cur.fetchall()}


def existing_indexes(cur, table: str) -> Set[str]:
    cur.execute(
        "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,))
    return {r["INDEX_NAME"] for r in cur.fetchall()}


# ============================================================
# 幂等执行
# ============================================================

class SchemaStats:
    def __init__(self):
        self.tables_created: List[str] = []
        self.tables_skipped: List[str] = []
        self.columns_added: List[str] = []
        self.columns_skipped: List[str] = []
        self.indexes_added: List[str] = []
        self.indexes_skipped: List[str] = []
        self.failed: List[Tuple[str, str]] = []

    @property
    def ok(self) -> bool:
        return not self.failed


def ensure_schema(conn, dry_run: bool = False, sections: Dict[str, List[str]] | None = None) -> SchemaStats:
    """把 schema 应用到当前库，幂等。只加表/加列/加索引，不删列不改类型。

    返回 SchemaStats；失败项记录在 .failed 且不抛异常（调用方决定是否中止）。
    """
    if sections is None:
        sections = parse_schema()

    st = SchemaStats()
    cur = conn.cursor()
    tables_before = existing_tables(cur)

    # ---- 1) 建表 ----
    for stmt in sections.get("tables", []):
        m = CREATE_TABLE_RE.match(stmt)
        if not m:
            continue
        table = m.group(1)
        if table in tables_before:
            st.tables_skipped.append(table)
            continue
        if not dry_run:
            try:
                cur.execute(stmt)
            except Exception as e:
                st.failed.append((f"CREATE TABLE {table}", str(e)))
                continue
        st.tables_created.append(table)

    if not dry_run:
        conn.commit()
        tables_now = existing_tables(cur)
    else:
        tables_now = tables_before | set(st.tables_created)

    # ---- 2) 加列 ----
    for stmt in sections.get("alter_columns", []):
        m = ALTER_ADD_COL_RE.match(stmt)
        if not m:
            continue
        table, column = m.group(1), m.group(2)
        if table not in tables_now:
            st.columns_skipped.append(f"{table}.{column}")
            continue
        if column in existing_columns(cur, table):
            st.columns_skipped.append(f"{table}.{column}")
            continue
        if not dry_run:
            try:
                cur.execute(stmt)
            except Exception as e:
                st.failed.append((f"ALTER {table} ADD {column}", str(e)))
                continue
        st.columns_added.append(f"{table}.{column}")

    if not dry_run:
        conn.commit()

    # ---- 3) 加索引 ----
    for stmt in sections.get("indexes", []):
        m = CREATE_INDEX_RE.match(stmt)
        if not m:
            continue
        index_name, table = m.group(1), m.group(2)
        if table not in tables_now:
            st.indexes_skipped.append(f"{table}.{index_name}")
            continue
        if index_name in existing_indexes(cur, table):
            st.indexes_skipped.append(f"{table}.{index_name}")
            continue
        if not dry_run:
            try:
                cur.execute(stmt)
            except Exception as e:
                st.failed.append((f"CREATE INDEX {table}.{index_name}", str(e)))
                continue
        st.indexes_added.append(f"{table}.{index_name}")

    if not dry_run:
        conn.commit()

    return st
