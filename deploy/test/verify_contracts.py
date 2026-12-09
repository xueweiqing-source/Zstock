#!/usr/bin/env python3
"""模块契约回归（不需要数据库 / 不需要外网）

存在原因：M0 把 `scrapers.py` 拆成 `services/providers/*` 时，`INDEX_SECMAP` 随文件
一起消失、`build_stock_pool()` 的返回结构也从 `{pool, stats}` 漂成了
`{pool_a, pool_hk, counts}`，但调用方 `run_pipeline.py` 没跟着改 ——
结果是**全流程一次都没跑通过**，而当时的 verify 脚本只覆盖到函数级，
谁都没发现。这个脚本专门盯这类"改了一半"的错。

覆盖：
A. 入口脚本静态符号契约：`S.xxx` / `A.xxx` / `D.xxx` ... 被引用的符号必须真实存在
B. `build_stock_pool()` 返回结构契约（假数据替换抓取，不联网）
C. 时间口径：仓库里不允许出现裸 `datetime.now()`（必须 `config.now_bj()`）

用法：
    python deploy/test/verify_contracts.py
"""
import ast
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


# 别名 → 模块。新增入口脚本时同步加到这里。
ALIAS_MODULES = {
    "S": "services.providers",
    "A": "analysis",
    "D": "db",
    "SS": "services.session",
    "R": "report_gen",
    "L": "llm",
    "C": "config",
    "JU": "services.jsonutil",
    "K": "services.klines",
    "N": "services.news",
    "IDX": "services.indices",
    "B": "backtest",
}

ENTRY_FILES = [
    "run_pipeline.py",
    "backtest.py",
    "report_gen.py",
    "scrapers.py",
    "analysis.py",
    "deploy/backfill_klines.py",
    "deploy/weekly_check.py",
    "deploy/migrate_2_0.py",
    "deploy/seed_demo.py",
]


def section_a():
    print("A. 入口脚本静态符号契约")
    import importlib
    total_missing = 0
    for rel in ENTRY_FILES:
        p = ROOT / rel
        if not p.exists():
            print(f"  - 跳过（不存在）{rel}")
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        per = {}
        for n in ast.walk(tree):
            if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id in ALIAS_MODULES):
                per.setdefault(n.value.id, set()).add(n.attr)
        for alias, names in sorted(per.items()):
            modname = ALIAS_MODULES[alias]
            try:
                m = importlib.import_module(modname)
            except Exception as e:  # noqa: BLE001
                check(f"{rel}: {alias} → {modname} 可导入", False, str(e)[:80])
                total_missing += 1
                continue
            miss = sorted(x for x in names if not hasattr(m, x))
            if miss:
                check(f"{rel}: {alias}.xxx 全部存在", False, f"缺失 {miss}")
                total_missing += len(miss)
    check("所有入口脚本引用的符号均存在", total_missing == 0, f"{total_missing} 处缺失")


def section_b():
    print("B. build_stock_pool() 返回结构契约")
    from services.providers import pool as P

    fake_a = [{"code": "600000", "name": "浦发银行", "market": "SH", "rank": 1,
               "source": "东财人气榜", "source_detail": "eastmoney"}]
    fake_hk = [{"code": "00700", "name": "腾讯控股", "market": "HK", "rank": 1,
                "source": "东财成交额", "source_detail": "eastmoney"}]
    origin = (P.EM.fetch_popularity, P.THS.fetch_hot,
              P.EM.fetch_hk_by_amount, P.EM.fetch_hk_by_change)
    try:
        P.EM.fetch_popularity = lambda *a, **k: list(fake_a)
        P.THS.fetch_hot = lambda *a, **k: list(fake_a)
        P.EM.fetch_hk_by_amount = lambda *a, **k: list(fake_hk)
        P.EM.fetch_hk_by_change = lambda *a, **k: []
        out = P.build_stock_pool()
    finally:
        (P.EM.fetch_popularity, P.THS.fetch_hot,
         P.EM.fetch_hk_by_amount, P.EM.fetch_hk_by_change) = origin

    for key in ("fetched_at", "pool", "stats", "pool_a", "pool_hk", "counts", "notes"):
        check(f"返回含 `{key}`", key in out, f"实际键 {sorted(out)}")

    check("`pool` 是列表（run_pipeline 直接遍历）", isinstance(out.get("pool"), list),
          f"实际 {type(out.get('pool')).__name__}")
    check("`pool` 长度 = A股 + 港股", len(out.get("pool") or []) == 2,
          f"实际 {len(out.get('pool') or [])}")

    st = out.get("stats") or {}
    for key in ("merged_a", "merged_hk", "total"):
        check(f"`stats.{key}` 存在且为整数", isinstance(st.get(key), int), f"实际 {st.get(key)!r}")
    check("stats.total = merged_a + merged_hk",
          st.get("total") == (st.get("merged_a") or 0) + (st.get("merged_hk") or 0))
    check("stats 与 counts 口径一致",
          st.get("merged_a") == (out.get("counts") or {}).get("a"))

    # run_pipeline 步骤 2/3 依赖每只标的带 code + market
    items = out.get("pool") or []
    check("每只标的都有 code / market",
          all(i.get("code") and i.get("market") for i in items))

    # report_gen 模板读 pool.stats.merged_a
    check("report_gen 依赖的 pool['stats'] 可直接取", bool(st))


def _bare_now_calls(path: Path):
    """用 AST 找 `datetime.now()`（无参调用）。注释/文档串天然不会被误判。"""
    hits = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return hits
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if (isinstance(f, ast.Attribute) and f.attr == "now"
                and isinstance(f.value, ast.Name) and f.value.id == "datetime"
                and not n.args and not n.keywords):
            hits.append(n.lineno)
    return hits


def section_c():
    print("C. 时间口径统一（禁止裸 datetime.now()）")
    skip_dirs = {"tests", "data", ".git", "build", "node_modules", "__pycache__"}
    offenders = []
    for p in ROOT.rglob("*.py"):
        if any(part in skip_dirs for part in p.parts):
            continue
        if p.name == "verify_contracts.py":
            continue
        for ln in _bare_now_calls(p):
            offenders.append(f"{p.relative_to(ROOT)}:{ln}")
    check("仓库内无裸 datetime.now()（统一走 config.now_bj）",
          not offenders, ", ".join(offenders[:6]))

    import config as C
    from datetime import datetime
    from zoneinfo import ZoneInfo
    expect = datetime.now(ZoneInfo(C.BJ_TZ)).replace(tzinfo=None)
    got = C.now_bj()
    check("config.now_bj() 返回北京时间（naive）",
          abs((got - expect).total_seconds()) < 5 and got.tzinfo is None,
          f"{got} vs {expect}")


def main() -> int:
    print("=" * 68)
    print("模块契约回归（无需 MySQL / 无需外网）")
    print("=" * 68)
    section_a()
    section_b()
    section_c()
    print()
    print("=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  失败：", f)
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
