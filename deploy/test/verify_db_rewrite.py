#!/usr/bin/env python3
"""验证 db.py 改造后的写入与查询路径（重点：P0 新列真的落库了）。

覆盖：save_run 全链路 / upsert_klines / 新 DAO（交易日历、股票主数据、任务日志）/
upsert 原地更新语义（ON DUPLICATE KEY UPDATE 不换主键）。

**会把目标库的业务表清空**，所以只在测试库上跑（见 `_guard.py`）：
    docker compose exec -e DB_NAME=zstock_test web python deploy/test/verify_db_rewrite.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import db as D  # noqa: E402
from _guard import require_test_db  # noqa: E402

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


D.init_db()

# 幂等准备：清空本次涉及的数据（先子表后主表，respect 外键）
# 注意：这一步是无 WHERE 的整表清空，必须挡在非测试库之外。
require_test_db("deploy/test/verify_db_rewrite.py")
with D.get_conn() as conn:
    for t in ("news_items", "quotes_snap", "predictions", "pool_items", "reports",
              "runs", "klines", "task_logs", "stock_master", "market_calendar"):
        D._exec(conn, f"DELETE FROM `{t}`")

print("=" * 72)
print("A. save_run 全链路（含 P0 新列）")
print("=" * 72)

RESULT = {
    "meta": {
        "run_id": "20261207_220000",
        "generated_at": "2026-12-07 22:00:00",
        "run_weekday": "周一",
        "news_window": "12-07 18:00~12-07 22:00",
        "is_trading_day": 1,                     # P0-1
        "skipped_reason": None,
        "target_date": "2026-12-08",             # P0-1
        "run_type": "scheduled",
    },
    "market_forecast": {
        "trend": "震荡", "composite_score": 52.5,
        "factors": ["因子A"], "risks": ["风险B"],
        "sentiment": {"score": 48.0, "label": "中性"},
    },
    "pool": {
        "pool_a": [{"code": "600519", "market": "SH", "name": "贵州茅台", "rank": 1,
                    "sources": ["东财"], "tags": ["白酒"]}],
        "pool_hk": [{"code": "00700", "market": "HK", "name": "腾讯控股", "rank": 2}],
        "fetched_at": "2026-12-07 22:00:00",
        "notes": ["池备注"],
    },
    "stocks": [{
        "code": "600519", "market": "SH", "name": "贵州茅台",
        "brief": "基本面稳健",
        "cross": {"direction": "看涨", "confidence": "高",
                  "composite_score": 72.0, "confidence_score": 85.0},  # P0-3
        "fundamental": {"score": 80, "verdict": "优秀", "direction": "看涨"},
        "valuation": {"score": 60, "verdict": "合理", "direction": "震荡"},
        "technical": {"score": 70, "verdict": "强势", "direction": "看涨"},
        "quote": {"price": 1520.5, "change_pct": 1.25, "pe_ttm": 22.3, "pb": 8.1},
        "tech_summary": {"ma20": 1500.0, "ma60": 1480.0, "rsi14": 62.0,
                         "macd_hist": 1.2, "pos_52w": 0.75, "chg_5d": 2.1},
    }],
    "news": {"count": 2},
    "news_list": [
        {"time": "2026-12-07 21:00:00", "title": "国内新闻一", "summary": "摘要",
         "url": "https://example.com/1", "source": "东方财富",
         "region": "domestic", "rank": 1},
        {"time": "2026-12-07 21:30:00", "title": "Foreign News", "summary": "sum",
         "url": "https://example.com/2", "source": "CNBC",
         "region": "foreign", "rank": 1},
    ],
    "_html_text": "<html>报告</html>",
    "_json_text": '{"ok":true}',
}

D.save_run(RESULT)

with D.get_conn() as conn:
    r = D._rows(D._exec(conn, "SELECT * FROM runs WHERE run_id=%s", ("20261207_220000",)))[0]
    check("runs 落库", r["run_id"] == "20261207_220000")
    check("P0-1 runs.is_trading_day 落库", r["is_trading_day"] == 1, f"值={r['is_trading_day']}")
    check("runs.skipped_reason 为 NULL", r["skipped_reason"] is None)

    p = D._rows(D._exec(conn, "SELECT * FROM predictions WHERE code='600519'"))[0]
    check("predictions 落库", p["direction"] == "看涨")
    check("P0-1 predictions.target_date 落库", str(p["target_date"]) == "2026-12-08",
          f"值={p['target_date']}")
    check("P0-3 confidence_score 落库", p["confidence_score"] == 85.0,
          f"值={p['confidence_score']}")
    check("run_type 默认 scheduled", p["run_type"] == "scheduled")
    check("三层分数落库", p["fund_score"] == 80 and p["val_score"] == 60 and p["tech_score"] == 70)

    q = D._rows(D._exec(conn, "SELECT * FROM quotes_snap WHERE code='600519'"))[0]
    check("quotes_snap 落库", q["price"] == 1520.5 and q["pb"] == 8.1)

    ns = D._rows(D._exec(conn, "SELECT * FROM news_items ORDER BY id"))
    check("news_items 落库 2 条", len(ns) == 2, f"实际 {len(ns)}")
    regions = {n["region"] for n in ns}
    check("news region 国内外分栏", regions == {"domestic", "foreign"}, f"实际 {regions}")
    check("news hash 已生成", all(n["hash"] and len(n["hash"]) == 64 for n in ns))
    check("news rank 落库", all(n["rank"] == 1 for n in ns))
    check("news fetched_at 落库", all(n["fetched_at"] is not None for n in ns))

    check("reports 落库", D.get_report_html("20261207_220000") == "<html>报告</html>")
    check("pool_items 落库 2 条",
          len(D._rows(D._exec(conn, "SELECT * FROM pool_items"))) == 2)

print("\n" + "=" * 72)
print("B. upsert 原地更新语义（ON DUPLICATE KEY UPDATE 不换主键）")

with D.get_conn() as conn:
    before = D._rows(D._exec(conn, "SELECT id FROM predictions WHERE code='600519'"))[0]["id"]

RESULT2 = dict(RESULT)
RESULT2["stocks"] = [dict(RESULT["stocks"][0])]
RESULT2["stocks"][0]["cross"] = {"direction": "看跌", "confidence": "低",
                                 "composite_score": 30.0, "confidence_score": 20.0}
RESULT2["_html_text"] = ""
RESULT2["_json_text"] = ""
RESULT2["news_list"] = []
RESULT2["meta"] = dict(RESULT["meta"], target_date="2026-12-09")
D.save_run(RESULT2)

with D.get_conn() as conn:
    rows = D._rows(D._exec(conn, "SELECT * FROM predictions WHERE code='600519'"))
    check("重复写入未产生新行", len(rows) == 1, f"实际 {len(rows)}")
    after = rows[0]["id"]
    check("主键 id 未变（原地更新，非先删后插）", before == after,
          f"{before} -> {after}")
    check("字段已更新", rows[0]["direction"] == "看跌" and rows[0]["confidence_score"] == 20.0)
    check("target_date 已更新", str(rows[0]["target_date"]) == "2026-12-09")

print("\n" + "=" * 72)
print("C. upsert_klines")
print("=" * 72)
n = D.upsert_klines("600519", "SH", [
    {"date": "2026-12-01", "open": 1500, "high": 1510, "low": 1495, "close": 1505, "volume": 100},
    {"date": "2026-12-02", "open": 1505, "high": 1515, "low": 1500, "close": 1512, "volume": 120},
], fq_type="hfq")
check("写入 2 根 K 线", n == 2, f"返回 {n}")
n2 = D.upsert_klines("600519", "SH", [
    {"date": "2026-12-01", "open": 1500, "high": 1520, "low": 1495, "close": 1518, "volume": 110},
], fq_type="hfq")
kl = D.get_klines("600519", "SH")
check("重复写入仍 2 根（幂等）", len(kl) == 2, f"实际 {len(kl)}")
check("K 线值已覆盖更新", kl[0]["close"] == 1518, f"实际 {kl[0]['close']}")
check("按日期升序返回", kl[0]["date"] <= kl[1]["date"])

print("\n" + "=" * 72)
print("D. 新 DAO：交易日历（P0-1 依据）")
print("=" * 72)
D.upsert_calendar("SH", [
    {"date": "2026-12-05", "is_trading_day": 0, "note": "周六"},
    {"date": "2026-12-06", "is_trading_day": 0, "note": "周日"},
    {"date": "2026-12-07", "is_trading_day": 1},
    {"date": "2026-12-08", "is_trading_day": 1},
    {"date": "2026-12-09", "is_trading_day": 1},
])
check("查交易日", D.is_trading_day("SH", "2026-12-07") is True)
check("查非交易日", D.is_trading_day("SH", "2026-12-05") is False)
check("日历无记录返回 None（调用方必须兜底）",
      D.is_trading_day("SH", "2026-12-31") is None)
nxt = D.next_trading_day("SH", "2026-12-05")
check("跨周末取下一交易日", nxt == "2026-12-07", f"实际 {nxt}")
check("无后续交易日返回 None（禁止按自然日+1兜底）",
      D.next_trading_day("SH", "2026-12-09") is None)

print("\n" + "=" * 72)
print("E. 新 DAO：股票主数据与搜索")
print("=" * 72)
D.upsert_stock_master([
    {"code": "600519", "market": "SH", "name": "贵州茅台", "industry": "白酒", "is_hot": 1, "hot_rank": 1},
    {"code": "000858", "market": "SZ", "name": "五粮液", "industry": "白酒", "is_hot": 1, "hot_rank": 2},
    {"code": "300750", "market": "SZ", "name": "宁德时代", "industry": "电池", "is_hot": 0},
    {"code": "AAPL", "market": "US", "name": "Apple Inc", "industry": "Tech", "is_hot": 0},
])
check("按代码搜索", len(D.search_stocks("600519")) == 1)
check("按名称模糊搜索", len(D.search_stocks("茅台")) == 1)
check("按行业词搜索命中多只", len(D.search_stocks("白酒")) == 2)
check("市场过滤", len(D.search_stocks("A", market="US")) == 1)
check("无匹配返回空", D.search_stocks("不存在的标的xyz") == [])
check("热点股列表", len(D.list_hot_stocks()) == 2)
check("热点股按 market 过滤", len(D.list_hot_stocks(market="SZ")) == 1)

print("\n" + "=" * 72)
print("F. 新 DAO：任务日志")
print("=" * 72)
tid = D.log_task_start("pipeline", {"run_id": "20261207_220000"})
check("log_task_start 返回 id", isinstance(tid, int) and tid > 0, f"id={tid}")
D.log_task_finish(tid, "succeeded", "完成 100 只")
logs = D.recent_task_logs("pipeline")
check("任务日志可查", len(logs) >= 1)
lg = logs[0]
check("状态已更新", lg["status"] == "succeeded")
check("耗时已计算", lg["duration_sec"] is not None, f"{lg['duration_sec']}s")
check("message 已记录", lg["message"] == "完成 100 只")

print("\n" + "=" * 72)
print("G. JSON 字段含字面量 ? 不再被误替换（旧 _q() 的坑）")
print("=" * 72)
RESULT3 = dict(RESULT)
RESULT3["meta"] = dict(RESULT["meta"], run_id="20261207_230000", target_date="2026-12-10")
RESULT3["stocks"] = [dict(RESULT["stocks"][0])]
RESULT3["stocks"][0]["brief"] = "结论：估值是否合理？需观察。含问号与 % 百分号"
RESULT3["news_list"] = []
RESULT3["_html_text"] = ""
RESULT3["_json_text"] = ""
D.save_run(RESULT3)
with D.get_conn() as conn:
    b = D._rows(D._exec(conn, "SELECT brief FROM predictions WHERE run_id='20261207_230000'"))[0]["brief"]
check("brief 中的 ? 与 % 原样落库", "？" in b and "是否合理？" in b, f"实际: {b[:40]}")

print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"   ✗ {f}")
    sys.exit(1)
print("全部通过：写入链路、P0 新列、upsert 语义、新 DAO 均正常。")
print("=" * 72)
