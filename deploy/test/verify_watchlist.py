#!/usr/bin/env python3
"""M2 自选池 + 自定义分组验收脚本（PRD §6.2 / §6.4，D8 多分组多对多）

覆盖：
A. 分组 DAO：默认组幂等播种 / 置顶 / 重名拒绝 / 重命名 / 排序 / 默认组不可删
B. 自选 DAO（D8）：缺省落默认组 / 幂等添加合并分组 / 一只属多组 / 按组筛选 /
   group_ids 全量替换 / 移出全部分组回落默认 / 删分组只解除关联不删自选 /
   批量 delete / add_to_group / remove_from_group + 兜底回落
C. 行情服务口径（防幻觉硬约束）：
   - **hfq K 线不得与不复权现价混算 52 周位置**（茅台 hfq 10430 vs 现价 1524 → 不能出 -334%）
   - 不复权 K 线 → 用现价重算；港/美股快照自带 52 周高低 → 用现价算
   - 涨速无可靠源 → 恒 None（不估算）；振幅由快照算
   - 衍生字段批量一次查询（N+1 消除）
D. 刷新技术约束（§6.2.3）：TTL 交易中 3s / 休市 30s + next_refresh_sec 5/30；
   singleflight 并发只打一次外网；失败返回旧快照 + is_stale；从未成功 → 空 quotes + stale
E. 预测联动：只取最新一期；不在当期池 → 无记录
F. API 全路由：鉴权 401 / CSRF 403 / 各错误分支 400/404 / 空池不打外网 /
   名称优先主数据 / 轻量轮询只回价格字段

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_watchlist.py
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_watchlist.py")

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")
os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def resp_text(r):
    """响应文本（jsonify 默认 ensure_ascii=True 会把中文转义，先还原再断言）。"""
    return json.dumps(r.get_json(silent=True) or {}, ensure_ascii=False)


def raises(fn, exc=ValueError):
    try:
        fn()
    except exc as e:
        return True, str(e)
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
    return False, ""


# ---------------------------------------------------------------- 合成夹具
# 三只标的覆盖三种口径：A 股 hfq / A 股不复权 / 港股（快照自带 52 周高低）
# ** pairs 一律 (market, code) 顺序 **（与 services/providers 及 _derived_map 归键一致）
HFQ = ("SH", "600001")        # 库内后复权（高点 10430），现价 1524.11
NONE_FQ = ("SH", "600002")    # 库内不复权（1245~1780），现价 1524.11
HK = ("HK", "00700")          # 快照 w52_high=700 / w52_low=380，现价 612.5
FIX_CODES = (HFQ, NONE_FQ, HK)
MASTER_NAME = "验收标的甲"
RUN_OLD, RUN_NEW = "20991231_235901", "20991231_235902"

# 快照假数据（替代外网；口径与 tencent.parse_quote 输出一致）
FAKE_QUOTES = {
    "600001": {"name": "验收标的甲", "code": "600001", "market": "SH",
               "price": 1524.11, "prev_close": 1502.0, "open": 1505.0,
               "change": 22.11, "change_pct": 1.47, "high": 1530.0, "low": 1503.5,
               "volume": 32000.0, "amount_wan": 487000.0, "turnover": 0.25,
               "pe_ttm": 23.19, "pb": 7.03, "mcap_float_yi": 19140.5,
               "mcap_yi": 19140.5, "quote_time": "20261209145959",
               "w52_high": None, "w52_low": None},   # A 股布局无 52 周字段
    "600002": {"name": "验收标的乙", "code": "600002", "market": "SH",
               "price": 1524.11, "prev_close": 1502.0, "open": 1505.0,
               "change": 22.11, "change_pct": 1.47, "high": 1530.0, "low": 1503.5,
               "volume": 32000.0, "amount_wan": 487000.0, "turnover": 0.25,
               "pe_ttm": 23.19, "pb": 7.03, "mcap_float_yi": 19140.5,
               "mcap_yi": 19140.5, "quote_time": "20261209145959",
               "w52_high": None, "w52_low": None},
    "00700": {"name": "腾讯控股", "code": "00700", "market": "HK",
              "price": 612.5, "prev_close": 617.75, "open": 616.0,
              "change": -5.25, "change_pct": -0.85, "high": 620.0, "low": 608.0,
              "volume": 18500000.0, "amount_wan": 1132000.0, "turnover": 0.2,
              "pe_ttm": 21.4, "pb": 4.1, "mcap_float_yi": 56000.0,
              "mcap_yi": 56000.0, "quote_time": "2026-12-09 16:08:00",
              "w52_high": 700.0, "w52_low": 380.0},
}


def trading_dates(n, start="2026-01-05"):
    import datetime as dt
    d = dt.date.fromisoformat(start)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def seed_klines(D):
    """hfq：9000~10430（最后收盘 10000）；none：1245~1780（最后收盘 1500）。

    量能用「前 15 根 100000 + 后 5 根 200000」造出确定的量比：
    v5=200000，v20=(15*100000+5*200000)/20=125000 → 1.6
    """
    dates = trading_dates(260)
    with D.get_conn() as conn:
        cur = conn.cursor()
        for market, code in FIX_CODES:
            cur.execute("DELETE FROM klines WHERE code=%s AND market=%s", (code, market))
        rows = []
        for i, d in enumerate(dates):
            vol = 200000.0 if i >= len(dates) - 5 else 100000.0
            # hfq：9000 起，最高 10430，末根 10000
            h = 9000.0 + (1430.0 if i == 100 else (1000.0 if i == len(dates) - 1 else (i % 7) * 100))
            rows.append((HFQ[1], HFQ[0], d, h, h, h, h, vol, "hfq"))
            # none：1245 起，最高 1780，末根 1500
            n = 1245.0 + (535.0 if i == 100 else (255.0 if i == len(dates) - 1 else (i % 7) * 30))
            rows.append((NONE_FQ[1], NONE_FQ[0], d, n, n, n, n, vol, "none"))
            # 港股 K 线也给 hfq（验证快照 52 周字段优先，不被库内口径污染）
            rows.append((HK[1], HK[0], d, 400.0 + i, 400.0 + i, 400.0 + i,
                         400.0 + i, vol, "hfq"))
        cur.executemany("""INSERT INTO klines
            (code, market, date, open, high, low, close, volume, fq_type)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
    return dates


def seed_master(D):
    D.upsert_stock_master([
        {"code": HFQ[1], "market": HFQ[0], "name": MASTER_NAME, "name_pinyin": "YSBDJ",
         "currency": "CNY", "industry": "验收", "status": "active", "is_hot": 0},
    ])


def seed_predictions(D):
    """两期预测：旧期给 600001 看跌，新期给 600001 看涨 + 00700 不在池。"""
    with D.get_conn() as conn:
        for rid, gen in ((RUN_OLD, "2099-12-31 23:59:01"), (RUN_NEW, "2099-12-31 23:59:02")):
            D._exec(conn, """INSERT INTO runs (run_id, generated_at, stock_count)
                VALUES (%s,%s,%s) ON DUPLICATE KEY UPDATE generated_at=VALUES(generated_at)""",
                    (rid, gen, 1))
        D._exec(conn, "DELETE FROM predictions WHERE run_id IN (%s,%s)", (RUN_OLD, RUN_NEW))
        D._exec(conn, """INSERT INTO predictions
            (run_id, code, market, name, direction, confidence, composite_score)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (RUN_OLD, HFQ[1], HFQ[0], MASTER_NAME, "看跌", "低", 41.0))
        D._exec(conn, """INSERT INTO predictions
            (run_id, code, market, name, direction, confidence, composite_score)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (RUN_NEW, HFQ[1], HFQ[0], MASTER_NAME, "看涨", "高", 80.8))


def clean(D):
    """只清本脚本造的数据 + 自选三表（测试库专属）。"""
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM watchlist_groups")
        cur.execute("DELETE FROM watchlist")
        cur.execute("DELETE FROM watch_groups")
        for market, code in FIX_CODES:
            cur.execute("DELETE FROM klines WHERE code=%s AND market=%s", (code, market))
        cur.execute("DELETE FROM stock_master WHERE code=%s AND market=%s", (HFQ[1], HFQ[0]))
        cur.execute("DELETE FROM predictions WHERE run_id IN (%s,%s)", (RUN_OLD, RUN_NEW))
        cur.execute("DELETE FROM runs WHERE run_id IN (%s,%s)", (RUN_OLD, RUN_NEW))


def main() -> int:  # noqa: PLR0915
    import db as D
    import config as C
    from services import watchlist_quotes as WQ
    from services.providers.base import cache

    D.init_db()
    clean(D)
    dates = seed_klines(D)
    seed_master(D)
    seed_predictions(D)
    cache.clear()

    # ==========================================================
    print("\nA. 分组 DAO（默认组播种 / 重名 / 重命名 / 排序 / 删除保护）")
    # ==========================================================
    d1 = D.ensure_default_watch_group()
    d2 = D.ensure_default_watch_group()
    check("默认分组播种成功", d1["name"] == D.DEFAULT_GROUP_NAME and bool(d1["is_default"]),
          str(d1))
    check("播种幂等（两次同 id）", d1["id"] == d2["id"], f"{d1['id']} vs {d2['id']}")
    DEF = d1["id"]

    g2 = D.create_watch_group("核心持仓")
    g3 = D.create_watch_group("观察池")
    check("新建分组 sort_order 递增", g3["sort_order"] > g2["sort_order"],
          f"{g2['sort_order']} / {g3['sort_order']}")
    groups = D.list_watch_groups()
    check("默认组置顶", groups[0]["id"] == DEF, str([g["name"] for g in groups]))
    check("分组列表带 count 字段", all("count" in g for g in groups))
    ok, msg = raises(lambda: D.create_watch_group("核心持仓"))
    check("重名拒绝", ok and "已存在" in msg, msg)
    ok, msg = raises(lambda: D.create_watch_group("   "))
    check("空名拒绝", ok and "不能为空" in msg, msg)
    ok, msg = raises(lambda: D.create_watch_group("默认分组"))
    check("与默认组重名也拒绝", ok, msg)

    renamed = D.update_watch_group(g3["id"], name="观察池B")
    check("重命名生效", renamed["name"] == "观察池B", str(renamed["name"]))
    ok, msg = raises(lambda: D.update_watch_group(g3["id"], name="核心持仓"))
    check("重命名撞名拒绝", ok and "已存在" in msg, msg)
    ok, msg = raises(lambda: D.update_watch_group(999999, name="x"))
    check("改不存在分组抛 ValueError", ok and "不存在" in msg, msg)
    moved = D.update_watch_group(g3["id"], sort_order=0)
    check("排序可改", moved["sort_order"] == 0, str(moved["sort_order"]))
    check("改排序后默认组仍置顶", D.list_watch_groups()[0]["id"] == DEF)
    check("get_watch_group 不存在返回 None", D.get_watch_group(999999) is None)

    ok, msg = raises(lambda: D.delete_watch_group(DEF))
    check("默认组不可删", ok and "默认分组不可删除" in msg, msg)
    ok, msg = raises(lambda: D.delete_watch_group(999999))
    check("删不存在分组抛 ValueError", ok and "不存在" in msg, msg)

    # ==========================================================
    print("\nB. 自选 DAO（D8 多分组 / 幂等 / 兜底回落 / 批量）")
    # ==========================================================
    w1 = D.add_watchlist(HFQ[1], HFQ[0], name=MASTER_NAME)
    check("缺省分组落默认组", w1["group_ids"] == [DEF], str(w1["group_ids"]))
    check("添加返回完整记录", w1["code"] == HFQ[1] and w1["market"] == HFQ[0])
    check("sort_order 自动递增", w1["sort_order"] >= 1, str(w1["sort_order"]))

    again = D.add_watchlist(HFQ[1], HFQ[0], group_ids=[g2["id"]])
    check("幂等添加不重复建记录", again["id"] == w1["id"], f"{again['id']} vs {w1['id']}")
    check("幂等添加合并分组（D8 多对多）", again["group_ids"] == sorted([DEF, g2["id"]]),
          str(again["group_ids"]))
    check("不传 note 不覆盖已有备注",
          D.add_watchlist(HFQ[1], HFQ[0], note="长期跟踪")["note"] == "长期跟踪")
    check("再添加不传 note 仍保留", D.get_watch_item(w1["id"])["note"] == "长期跟踪")

    w2 = D.add_watchlist(HK[1], HK[0], name="腾讯控股", group_ids=[g2["id"]])
    check("显式分组不落默认组", w2["group_ids"] == [g2["id"]], str(w2["group_ids"]))
    w3 = D.add_watchlist(NONE_FQ[1], NONE_FQ[0], group_ids=[g2["id"], g3["id"]])
    check("一只可属多个分组", len(w3["group_ids"]) == 2, str(w3["group_ids"]))
    check("group_ids 去重", D.add_watchlist(NONE_FQ[1], NONE_FQ[0],
                                          group_ids=[g2["id"], g2["id"]])["group_ids"]
          == sorted([g2["id"], g3["id"]]))

    ok, msg = raises(lambda: D.add_watchlist("600003", "SH", group_ids=[999999]))
    check("分组不存在拒绝", ok and "分组不存在" in msg, msg)
    ok, msg = raises(lambda: D.add_watchlist("", "SH"))
    check("空 code 拒绝", ok, msg)

    check("list_watchlist 全量 3 条", len(D.list_watchlist()) == 3, str(len(D.list_watchlist())))
    in_g2 = D.list_watchlist(g2["id"])
    check("按组筛选正确（组2 含 3 只）", len(in_g2) == 3, str(len(in_g2)))
    check("按组筛选返回 group_ids（不只当前组）",
          all(len(x["group_ids"]) >= 1 for x in in_g2))
    check("组3 只含 600002", [x["code"] for x in D.list_watchlist(g3["id"])] == [NONE_FQ[1]],
          str([x["code"] for x in D.list_watchlist(g3["id"])]))
    check("空分组返回空列表", D.list_watchlist(999999) == [])
    check("watchlist_pairs 返回全部对", len(D.watchlist_pairs()) == 3)
    check("get_watch_by_code 命中", (D.get_watch_by_code(HFQ[1], HFQ[0]) or {}).get("id") == w1["id"])
    check("get_watch_by_code 未命中返回 None", D.get_watch_by_code("999999", "SH") is None)

    # PATCH：group_ids 全量替换语义
    patched = D.update_watchlist(w3["id"], group_ids=[g3["id"]])
    check("PATCH group_ids 全量替换（不是追加）", patched["group_ids"] == [g3["id"]],
          str(patched["group_ids"]))
    patched = D.update_watchlist(w3["id"], group_ids=[])
    check("PATCH 空分组 → 回落默认组（兜底）", patched["group_ids"] == [DEF],
          str(patched["group_ids"]))
    patched = D.update_watchlist(w3["id"], note="财报前观察", sort_order=99)
    check("PATCH 备注生效", patched["note"] == "财报前观察", str(patched["note"]))
    check("PATCH 排序生效", patched["sort_order"] == 99, str(patched["sort_order"]))
    check("PATCH 不传 group_ids 不动分组", patched["group_ids"] == [DEF])
    ok, msg = raises(lambda: D.update_watchlist(999999, note="x"))
    check("PATCH 不存在自选抛 ValueError", ok and "不存在" in msg, msg)

    # 批量：加入分组（幂等）
    r = D.batch_watchlist("add_to_group", [w1["id"], w2["id"]], group_id=g3["id"])
    check("批量加入分组 affected=2", r["affected"] == 2, str(r))
    r = D.batch_watchlist("add_to_group", [w1["id"], w2["id"]], group_id=g3["id"])
    check("批量加入分组幂等（重复 affected=0）", r["affected"] == 0, str(r))
    # 批量：移出分组（w2 只在 g2/g3，移出 g3 后仍有 g2 → 不回落）
    r = D.batch_watchlist("remove_from_group", [w2["id"]], group_id=g3["id"])
    check("批量移出分组 affected=1", r["affected"] == 1, str(r))
    check("还有其他组时不回落", r["fallback"] == 0, str(r))
    check("移出后仍在 g2", g2["id"] in D.get_watch_item(w2["id"])["group_ids"])
    # 批量：移出唯一分组 → 回落默认
    D.update_watchlist(w2["id"], group_ids=[g3["id"]])
    r = D.batch_watchlist("remove_from_group", [w2["id"]], group_id=g3["id"])
    check("移出唯一分组触发兜底回落", r["fallback"] == 1, str(r))
    check("回落后落在默认组", D.get_watch_item(w2["id"])["group_ids"] == [DEF],
          str(D.get_watch_item(w2["id"])["group_ids"]))
    ok, msg = raises(lambda: D.batch_watchlist("bogus", [w1["id"]]))
    check("未知批量操作拒绝", ok, msg)
    ok, msg = raises(lambda: D.batch_watchlist("delete", []))
    check("空 ids 拒绝", ok, msg)
    ok, msg = raises(lambda: D.batch_watchlist("add_to_group", [w1["id"]]))
    check("加入分组缺 group_id 拒绝", ok and "group_id" in msg, msg)
    ok, msg = raises(lambda: D.batch_watchlist("add_to_group", [w1["id"]], group_id=999999))
    check("批量操作分组不存在拒绝", ok and "不存在" in msg, msg)
    # 批量删除用临时标的，避免把后续行情口径段要用的夹具删掉
    w_tmp = D.add_watchlist("600009", "SH", name="待删临时标的")
    r = D.batch_watchlist("delete", [w_tmp["id"], 999999])
    check("批量删除跳过不存在 id（affected=1）", r["affected"] == 1, str(r))
    check("删自选级联清关联", D.get_watch_item(w_tmp["id"]) is None)
    with D.get_conn() as conn:
        n = D._rows(D._exec(conn, "SELECT COUNT(*) n FROM watchlist_groups WHERE watch_id=%s",
                            (w_tmp["id"],)))[0]["n"]
    check("关联表无残留", int(n) == 0, str(n))

    # 删分组：只解除关联，不删自选；无组标的回落默认
    D.update_watchlist(w2["id"], group_ids=[g2["id"]])
    before_ids = {x["id"] for x in D.list_watchlist()}
    res = D.delete_watch_group(g2["id"])
    check("删分组返回组名", res["deleted"] == "核心持仓", str(res))
    check("删分组触发兜底回落", res["fallback"] >= 1, str(res))
    after = {x["id"]: x for x in D.list_watchlist()}
    check("删分组不删自选本体", set(after) == before_ids, f"{before_ids} vs {set(after)}")
    check("被删组的标的回落默认组", after[w2["id"]]["group_ids"] == [DEF],
          str(after[w2["id"]]["group_ids"]))
    check("多组标的只解除该组关联", after[w1["id"]]["group_ids"] == sorted([DEF, g3["id"]]),
          str(after[w1["id"]]["group_ids"]))
    check("分组已消失", D.get_watch_group(g2["id"]) is None)

    # ==========================================================
    print("\nC. 行情衍生字段口径（防幻觉：复权口径不得混算）")
    # ==========================================================
    dm = WQ._derived_map([HFQ, NONE_FQ, HK])
    check("批量衍生 map 覆盖 3 只", len(dm) == 3, str(list(dm)))
    hfq_d = dm[HFQ]
    check("量比(5/20)=1.6", abs(hfq_d["vol_ratio"] - 1.6) < 1e-6, str(hfq_d["vol_ratio"]))
    check("derived_as_of 是 K 线最后日期", hfq_d["derived_as_of"] == dates[-1],
          str(hfq_d["derived_as_of"]))
    # **口径硬约束**：库内是 hfq，52 周高低绝不能从这里出（会与现价不可比）
    check("衍生 map 不含 52 周高低（改由前复权源提供）",
          "w52_high" not in hfq_d and "w52_low" not in hfq_d and "pos_52w" not in hfq_d,
          str(sorted(hfq_d)))
    check("衍生 map 只含比值类字段",
          set(hfq_d) == {"vol_ratio", "chg_5d", "chg_20d", "derived_as_of"}, str(sorted(hfq_d)))
    check("无 K 线 → 衍生字段全 None（不估算）",
          all(v is None for k, v in WQ._derived_one([]).items()))
    check("空 pairs → 空 map", WQ._derived_map([]) == {})

    # N+1 消除：3 只标的只发 1 条 SQL
    orig_exec = D._exec
    calls = []

    def counting_exec(conn, sql, params=()):
        calls.append(sql)
        return orig_exec(conn, sql, params)

    D._exec = counting_exec
    try:
        WQ._derived_map([HFQ, NONE_FQ, HK])
    finally:
        D._exec = orig_exec
    check("衍生字段批量一次查询（N+1 消除）", len(calls) == 1, f"实际 {len(calls)} 条 SQL")
    check("用窗口函数按标的分区取最近 N 根",
          bool(calls) and "ROW_NUMBER()" in calls[0] and "PARTITION BY market, code" in calls[0])

    # 合成 item：三种口径分别验证 52 周位置
    watches = {w["id"]: w for w in D.list_watchlist()}
    wl = D.list_watchlist()
    by_code = {(w["market"], w["code"]): w for w in wl}
    raw = {f"{m}.{c}": FAKE_QUOTES[c] for m, c in FIX_CODES}
    preds = D.latest_predictions_map([HFQ, NONE_FQ, HK])

    # --- 52 周取源：A 股东财 f174/f175（前复权），港美股快照自带 ---
    # 东财替身：只对 A 股两只给值；港股走快照分支不该问东财
    em_calls = []

    def fake_week52(market, code):
        em_calls.append((market, code))
        return {"600001": {"high": 1600.0, "low": 1200.0, "source": "东方财富"},
                "600002": {"high": 1780.0, "low": 1245.0, "source": "东方财富"}}.get(code, {})

    orig_w52 = WQ.EM.fetch_week52
    WQ.EM.fetch_week52 = fake_week52
    cache.clear()
    try:
        w52map = WQ._week52_map(list(FIX_CODES), raw)
        check("港股 52 周取快照（不额外问东财）",
              w52map[HK]["source"] == "腾讯财经" and ("HK", "00700") not in em_calls,
              str(w52map.get(HK)))
        check("A 股 52 周走东财（腾讯那两个位置是涨跌停价）",
              w52map[HFQ]["high"] == 1600.0 and ("SH", "600001") in em_calls,
              str(w52map.get(HFQ)))
        check("空 pairs → 空 52 周 map", WQ._week52_map([]) == {})
        # 缓存：同标的第二次不再打东财（日级量，10min TTL）
        n_before = len(em_calls)
        WQ._week52_map([HFQ], raw)
        check("52 周缓存命中（不跟 5s 轮询叠加外网）", len(em_calls) == n_before,
              f"{n_before} → {len(em_calls)}")
        # 东财失败 → 该标的不出现在 map（绝不拿库内 hfq 顶替）
        WQ.EM.fetch_week52 = lambda m, c: {}
        cache.clear()
        miss = WQ._week52_map([HFQ], raw)
        check("两源都缺 → 不进 map（上层置 None）", HFQ not in miss, str(miss))
        WQ.EM.fetch_week52 = fake_week52
        cache.clear()
        w52map = WQ._week52_map(list(FIX_CODES), raw)
    finally:
        WQ.EM.fetch_week52 = orig_w52

    it_hfq = WQ._merge_item(by_code[HFQ], raw, preds.get(HFQ), dm[HFQ], w52map.get(HFQ))
    check("**52 周高低是前复权值，不是库内 hfq（10430）**",
          it_hfq["w52_high"] == 1600.0 and it_hfq["w52_low"] == 1200.0,
          f"{it_hfq['w52_high']}/{it_hfq['w52_low']}")
    expect_hfq = round((1524.11 - 1200.0) / (1600.0 - 1200.0) * 100, 1)
    check("52 周位置 = (现价-低)/(高-低)，三者同口径",
          abs(it_hfq["pos_52w"] - expect_hfq) < 1e-9,
          f"{it_hfq['pos_52w']} vs {expect_hfq}")
    check("位置落在 [0,100]（旧 bug：hfq 混算出 -334.5%）",
          0 <= it_hfq["pos_52w"] <= 100, str(it_hfq["pos_52w"]))
    check("带 52 周来源标识（前端可标注）", it_hfq["w52_source"] == "东方财富",
          str(it_hfq["w52_source"]))
    check("比值类衍生字段仍来自库内 K 线",
          abs(it_hfq["vol_ratio"] - 1.6) < 1e-6 and it_hfq["derived_as_of"] == dates[-1],
          f"{it_hfq['vol_ratio']} / {it_hfq['derived_as_of']}")
    check("内部字段不外泄", "_kline_fq" not in it_hfq and "_kline_close" not in it_hfq)

    # 缺口：两源都没有 → 三个字段全 None，不估算、不拿 hfq 顶替
    # （显式传 {} 表示"已查过且无值"；传 None 会触发单只兜底再查一次）
    it_gap = WQ._merge_item(by_code[HFQ], raw, None, dm[HFQ], {})
    check("52 周缺口 → 高/低/位置全 None（如实标缺口）",
          it_gap["w52_high"] is None and it_gap["w52_low"] is None
          and it_gap["pos_52w"] is None and it_gap["w52_source"] is None,
          f"{it_gap['w52_high']}/{it_gap['w52_low']}/{it_gap['pos_52w']}")
    check("52 周缺口不影响比值类字段", it_gap["vol_ratio"] is not None,
          str(it_gap["vol_ratio"]))

    it_none = WQ._merge_item(by_code[NONE_FQ], raw, None, dm[NONE_FQ], w52map.get(NONE_FQ))
    expect_none = round((1524.11 - 1245.0) / (1780.0 - 1245.0) * 100, 1)
    check("第二只 A 股位置用现价算",
          abs(it_none["pos_52w"] - expect_none) < 1e-9,
          f"{it_none['pos_52w']} vs {expect_none}")

    it_hk = WQ._merge_item(by_code[HK], raw, None, dm[HK], w52map.get(HK))
    check("港股用快照 52 周高低（700/380）",
          it_hk["w52_high"] == 700.0 and it_hk["w52_low"] == 380.0,
          f"{it_hk['w52_high']}/{it_hk['w52_low']}")
    expect_hk = round((612.5 - 380.0) / (700.0 - 380.0) * 100, 1)
    check("港股位置用现价算（72.7）", abs(it_hk["pos_52w"] - expect_hk) < 1e-9,
          f"{it_hk['pos_52w']} vs {expect_hk}")
    check("港股 52 周来源标腾讯", it_hk["w52_source"] == "腾讯财经", str(it_hk["w52_source"]))
    check("港股比值类字段仍取库内 K 线（不被快照覆盖）",
          it_hk["chg_5d"] is not None and it_hk["derived_as_of"] == dates[-1],
          str(it_hk["derived_as_of"]))

    check("涨速无可靠源 → 恒 None（不估算）", it_hfq["speed"] is None)
    check("振幅由快照算 (1530-1503.5)/1502",
          abs(it_hfq["amplitude"] - round((1530.0 - 1503.5) / 1502.0 * 100, 2)) < 1e-9,
          str(it_hfq["amplitude"]))
    check("实时字段透传", it_hfq["price"] == 1524.11 and it_hfq["pe_ttm"] == 23.19
          and it_hfq["pb"] == 7.03)
    check("has_quote=True", it_hfq["has_quote"] is True)
    no_q = WQ._merge_item(by_code[HFQ], {}, None, dm[HFQ], w52map.get(HFQ))
    check("无行情 → has_quote=False 且价格 None（不编造）",
          no_q["has_quote"] is False and no_q["price"] is None)
    check("无行情但有 52 周高低 → 位置仍 None（没有现价不硬算）",
          no_q["w52_high"] == 1600.0 and no_q["pos_52w"] is None, str(no_q["pos_52w"]))
    check("无行情时名称回落管理字段", no_q["name"] == MASTER_NAME, str(no_q["name"]))

    # ==========================================================
    print("\nD. 刷新技术约束（TTL / singleflight / stale 降级）")
    # ==========================================================
    orig_fetch = WQ.TX.fetch_quotes_batch
    orig_any = WQ.SS.any_trading
    orig_ttl, orig_ttl_idle = C.QUOTE_CACHE_TTL, C.QUOTE_CACHE_TTL_IDLE
    state = {"calls": 0, "fail": False, "delay": 0.0}

    def fake_batch(pairs):
        state["calls"] += 1
        if state["delay"]:
            time.sleep(state["delay"])
        if state["fail"]:
            raise RuntimeError("模拟外网不可达")
        return {c: FAKE_QUOTES[c] for _m, c in pairs if c in FAKE_QUOTES}

    WQ.TX.fetch_quotes_batch = fake_batch
    try:
        # --- TTL：交易中 3s（过期后重拉）---
        cache.clear()
        WQ.SS.any_trading = lambda keys: True
        state.update(calls=0, fail=False, delay=0.0)
        p1 = WQ.get_watchlist_quotes([HFQ])
        check("交易中 next_refresh_sec=5", p1["next_refresh_sec"] == 5, str(p1["next_refresh_sec"]))
        check("交易中 trading=True", p1["trading"] is True)
        check("首次拉取 is_stale=False", p1["is_stale"] is False)
        check("快照含价格", p1["quotes"]["SH.600001"]["price"] == 1524.11)
        WQ.get_watchlist_quotes([HFQ])
        check("TTL 内命中缓存（不重复打外网）", state["calls"] == 1, str(state["calls"]))
        time.sleep(C.QUOTE_CACHE_TTL + 0.3)
        WQ.get_watchlist_quotes([HFQ])
        check("交易时段 TTL=3s 到期后重拉", state["calls"] == 2, str(state["calls"]))

        # --- TTL：休市 30s（3s 后仍命中）---
        cache.clear()
        WQ.SS.any_trading = lambda keys: False
        state.update(calls=0)
        p2 = WQ.get_watchlist_quotes([HFQ])
        check("休市 next_refresh_sec=30（降频）", p2["next_refresh_sec"] == 30,
              str(p2["next_refresh_sec"]))
        check("休市 trading=False", p2["trading"] is False)
        time.sleep(C.QUOTE_CACHE_TTL + 0.3)
        WQ.get_watchlist_quotes([HFQ])
        check("休市 TTL=30s，3s 后仍命中缓存", state["calls"] == 1, str(state["calls"]))

        # --- singleflight：并发只打一次外网 ---
        cache.clear()
        WQ.SS.any_trading = lambda keys: True
        state.update(calls=0, delay=0.35)
        barrier = threading.Barrier(5)
        results = []

        def worker():
            barrier.wait()
            results.append(WQ.get_watchlist_quotes([HFQ, HK]))

        ts = [threading.Thread(target=worker) for _ in range(5)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=20)
        state["delay"] = 0.0
        check("singleflight：5 并发只打 1 次外网", state["calls"] == 1, str(state["calls"]))
        check("并发结果全部拿到行情", len(results) == 5
              and all(r["quotes"].get("SH.600001") for r in results), str(len(results)))

        # --- stale 降级：失败返回旧快照 ---
        cache.clear()
        C.QUOTE_CACHE_TTL = 0          # 让每次调用都走刷新路径
        state.update(calls=0, fail=False)
        good = WQ.get_watchlist_quotes([HFQ])
        old_time = good["fetched_at"]
        state["fail"] = True
        bad = WQ.get_watchlist_quotes([HFQ])
        check("外网失败 → is_stale=True", bad["is_stale"] is True)
        check("外网失败 → 返回上一份快照（价格不丢）",
              bad["quotes"]["SH.600001"]["price"] == 1524.11, str(bad["quotes"]))
        check("stale 时 fetched_at 是旧快照时间", bad["fetched_at"] == old_time,
              f"{bad['fetched_at']} vs {old_time}")
        # --- 从未成功过 ---
        cache.clear()
        never = WQ.get_watchlist_quotes([HFQ])
        check("从未成功 → quotes 为空 + is_stale=True",
              never["quotes"] == {} and never["is_stale"] is True, str(never))
        check("从未成功 → fetched_at=None", never["fetched_at"] is None)
        C.QUOTE_CACHE_TTL = orig_ttl

        # --- 缓存 key 与标的集合相关（排序去重）---
        k1 = WQ._cache_key([HFQ, HK])
        k2 = WQ._cache_key([HK, HFQ, HFQ])
        check("cache key 排序去重（顺序/重复无关）", k1 == k2, f"{k1} vs {k2}")
        check("增删标的自然换 key", WQ._cache_key([HFQ]) != k1)
        check("市场→session 键映射", WQ._session_keys([HFQ, HK]) == ["A", "HK"],
              str(WQ._session_keys([HFQ, HK])))
        check("未知市场回落 A", WQ._session_keys([("XX", "1")]) == ["A"])

        # --- _fetch_raw 全失败返回 None（触发 stale）---
        state["fail"] = True
        check("_fetch_raw 异常 → None", WQ._fetch_raw([HFQ]) is None)
        state["fail"] = False
        fr = WQ._fetch_raw([HFQ, HK])
        check("_fetch_raw 按 MARKET.CODE 归键", set(fr) == {"SH.600001", "HK.00700"}, str(set(fr)))

        # --- slim_quotes 只回价格类字段 ---
        cache.clear()
        pack = WQ.get_watchlist_quotes([HFQ, HK])
        slim = WQ.slim_quotes(pack, D.list_watchlist())
        check("轻量轮询条数与自选一致", len(slim["items"]) == len(D.list_watchlist()))
        s0 = next(x for x in slim["items"] if x["code"] == HFQ[1])
        check("轻量轮询含价格字段", s0["price"] == 1524.11 and s0["change_pct"] == 1.47)
        check("轻量轮询不含估值/衍生/预测/分组字段",
              not any(k in s0 for k in ("pe_ttm", "pb", "pos_52w", "vol_ratio",
                                        "pred_direction", "group_ids", "note")),
              str(sorted(s0)))
        # 16 → 20：§6.3 美股底座补了 4 个**口径元数据**（currency / volume_unit /
        # amount_unit / mcap_unit）。轮询必须带，否则首屏标了 $ 与「万美元」，
        # 5s 后轮询覆盖成裸数字，用户看到的口径会来回跳。仍不含估值/衍生/预测/分组。
        check("轻量轮询字段数=20（id/code/market + 13 价格字段 + 4 口径元数据）",
              len(s0) == 20, str(len(s0)))
        check("轻量轮询带币种与单位口径",
              all(k in s0 for k in ("currency", "volume_unit", "amount_unit", "mcap_unit")),
              str(sorted(s0)))
        check("轻量轮询带刷新元信息",
              all(k in slim for k in ("fetched_at", "is_stale", "next_refresh_sec", "trading")))
    finally:
        WQ.TX.fetch_quotes_batch = orig_fetch
        WQ.SS.any_trading = orig_any
        C.QUOTE_CACHE_TTL, C.QUOTE_CACHE_TTL_IDLE = orig_ttl, orig_ttl_idle

    # ==========================================================
    print("\nE. 预测联动（只取最新一期 / 不在池无记录）")
    # ==========================================================
    pm = D.latest_predictions_map([HFQ, NONE_FQ, HK])
    check("命中最新一期预测", HFQ in pm, str(list(pm)))
    check("取的是新期（看涨 80.8），不是旧期（看跌 41）",
          pm[HFQ]["direction"] == "看涨" and abs(pm[HFQ]["composite_score"] - 80.8) < 1e-9,
          str(pm.get(HFQ)))
    check("run_id 是新期", pm[HFQ]["run_id"] == RUN_NEW, str(pm[HFQ]["run_id"]))
    check("不在当期池 → 无记录（不伪造）", HK not in pm and NONE_FQ not in pm, str(list(pm)))
    check("空 pairs → 空 map", D.latest_predictions_map([]) == {})

    # ==========================================================
    print("\nF. API（鉴权 / CSRF / 错误分支 / 空池不打外网 / 名称权威源）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    for path in ("/api/watchlist", "/api/watchlist/quotes", "/api/groups",
                 f"/api/groups/{DEF}/stocks"):
        r = cli.get(path)
        check(f"匿名 GET {path} → 401", r.status_code == 401, str(r.status_code))

    r = cli.post("/api/login", json={"username": os.environ["SF_ADMIN_USER"],
                                     "password": os.environ["SF_ADMIN_PASSWORD"]})
    csrf = (r.get_json() or {}).get("csrf_token", "")
    check("登录成功", r.status_code == 200 and bool(csrf), str(r.status_code))
    H = {"X-CSRF-Token": csrf}

    for method, path, body in (
        ("POST", "/api/watchlist", {"code": "600001", "market": "SH"}),
        ("POST", "/api/groups", {"name": "x"}),
        ("POST", "/api/watchlist/batch", {"action": "delete", "ids": [1]}),
        ("PATCH", f"/api/watchlist/{w1['id']}", {"note": "x"}),
        ("DELETE", f"/api/watchlist/{w1['id']}", None),
        ("PATCH", f"/api/groups/{DEF}", {"name": "x"}),
        ("DELETE", f"/api/groups/{g3['id']}", None),
    ):
        r = cli.open(path, method=method, json=body)
        check(f"{method} {path} 无 CSRF → 403", r.status_code == 403, str(r.status_code))
    r = cli.post("/api/watchlist", json={"code": "600001", "market": "SH"},
                 headers={"X-CSRF-Token": "bogus"})
    check("错误 CSRF → 403", r.status_code == 403, str(r.status_code))

    # 行情边界替身：API 段不打真实外网，但保留 TTL/合成逻辑
    api_state = {"calls": 0}

    def fake_raw(pairs):
        api_state["calls"] += 1
        return {f"{m.upper()}.{c.upper()}": FAKE_QUOTES[c]
                for m, c in pairs if c in FAKE_QUOTES}

    orig_raw = WQ._fetch_raw
    WQ._fetch_raw = fake_raw
    WQ.SS.any_trading = lambda keys: False
    # 52 周东财替身（API 段同样不打真实外网）
    orig_w52_api = WQ.EM.fetch_week52
    WQ.EM.fetch_week52 = lambda m, c: {
        "600001": {"high": 1600.0, "low": 1200.0, "source": "东方财富"},
        "600002": {"high": 1780.0, "low": 1245.0, "source": "东方财富"},
    }.get(c, {})
    try:
        cache.clear()
        # 空池：不打外网
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM watchlist_groups")
            D._exec(conn, "DELETE FROM watchlist")
        api_state["calls"] = 0
        r = cli.get("/api/watchlist")
        body = r.get_json() or {}
        check("空池 GET 200", r.status_code == 200, str(r.status_code))
        check("空池 items=[] 且 total=0", body.get("items") == [] and body.get("total") == 0)
        check("空池不打外网", api_state["calls"] == 0, str(api_state["calls"]))
        check("空池仍返回 groups 与刷新元信息",
              isinstance(body.get("groups"), list) and body.get("next_refresh_sec") == 5,
              str(body.get("next_refresh_sec")))
        r = cli.get("/api/watchlist/quotes")
        check("空池轻量轮询 200 且 items=[]",
              r.status_code == 200 and (r.get_json() or {}).get("items") == [])
        check("空池轻量轮询也不打外网", api_state["calls"] == 0, str(api_state["calls"]))

        # 添加：参数校验
        for body_in, kw in (
            ({"market": "SH"}, "code / market 不能为空"),
            ({"code": "600001"}, "code / market 不能为空"),
            ({"code": "600001", "market": "KR"}, "不支持的市场"),
            ({"code": "600001!", "market": "SH"}, "code 格式非法"),
            ({"code": "1" * 17, "market": "SH"}, "code 格式非法"),
            ({"code": "600001", "market": "SH", "group_ids": "1"}, "group_ids 必须是数组"),
            ({"code": "600001", "market": "SH", "note": 123}, "note 必须是字符串"),
            ({"code": "600001", "market": "SH", "group_ids": [999999]}, "分组不存在"),
        ):
            r = cli.post("/api/watchlist", headers=H, json=body_in)
            check(f"POST 校验拒绝（{kw}）400",
                  r.status_code == 400 and kw in resp_text(r),
                  f"{r.status_code} {resp_text(r)[:90]}")

        # 添加成功：名称优先主数据
        r = cli.post("/api/watchlist", headers=H,
                     json={"code": HFQ[1].lower(), "market": "sh", "name": "用户乱填"})
        body = r.get_json() or {}
        check("POST 添加 201", r.status_code == 201, str(r.status_code))
        check("code/market 归一化为大写",
              body["item"]["code"] == HFQ[1] and body["item"]["market"] == HFQ[0], str(body["item"]))
        check("名称优先取主数据（不被请求体覆盖）", body["item"]["name"] == MASTER_NAME,
              str(body["item"]["name"]))
        check("缺省落默认组", body["item"]["group_ids"] == [DEF], str(body["item"]["group_ids"]))
        wid1 = body["item"]["id"]
        r = cli.post("/api/watchlist", headers=H,
                     json={"code": HFQ[1], "market": HFQ[0], "group_ids": [g3["id"]]})
        body = r.get_json() or {}
        check("重复添加幂等（同 id）", body["item"]["id"] == wid1, str(body["item"]))
        check("重复添加合并分组", body["item"]["group_ids"] == sorted([DEF, g3["id"]]),
              str(body["item"]["group_ids"]))
        r = cli.post("/api/watchlist", headers=H,
                     json={"code": HK[1], "market": HK[0], "group_ids": [g3["id"]],
                           "note": "港股观察"})
        wid2 = (r.get_json() or {})["item"]["id"]
        check("港股添加 201", r.status_code == 201, str(r.status_code))

        # 全量列表
        cache.clear()
        r = cli.get("/api/watchlist")
        body = r.get_json() or {}
        check("GET /api/watchlist 200", r.status_code == 200, str(r.status_code))
        check("items 含 2 只", len(body.get("items") or []) == 2, str(len(body.get("items") or [])))
        it = next(x for x in body["items"] if x["code"] == HFQ[1])
        check("列表带实时字段", it["price"] == 1524.11 and it["pe_ttm"] == 23.19)
        check("列表带衍生字段", it["vol_ratio"] is not None and it["pos_52w"] is not None)
        check("API 52 周高低是前复权值（不是库内 hfq 10430）",
              it["w52_high"] == 1600.0 and it["w52_low"] == 1200.0,
              f"{it['w52_high']}/{it['w52_low']}")
        check("API 52 周位置与现价同口径",
              abs(it["pos_52w"] - round((1524.11 - 1200.0) / 400.0 * 100, 1)) < 1e-9,
              str(it["pos_52w"]))
        check("API 带 52 周来源", it["w52_source"] == "东方财富", str(it["w52_source"]))
        check("列表带预测联动（最新一期看涨）",
              it["pred_direction"] == "看涨" and abs(it["pred_score"] - 80.8) < 1e-9,
              str(it["pred_direction"]))
        check("列表带 group_ids", it["group_ids"] == sorted([DEF, g3["id"]]))
        check("列表带 groups 与刷新元信息",
              isinstance(body.get("groups"), list) and "is_stale" in body
              and "next_refresh_sec" in body and "trading" in body)
        check("涨速缺口如实返回 null", it["speed"] is None)
        hk_it = next(x for x in body["items"] if x["code"] == HK[1])
        check("不在当期池的标的预测字段为 null", hk_it["pred_direction"] is None)
        check("休市时 next_refresh_sec=30", body["next_refresh_sec"] == 30,
              str(body["next_refresh_sec"]))

        # 分组筛选
        r = cli.get(f"/api/watchlist?group_id={g3['id']}")
        check("按组筛选 200 且 2 只", r.status_code == 200
              and len((r.get_json() or {}).get("items") or []) == 2, str(r.status_code))
        r = cli.get("/api/watchlist?group_id=abc")
        check("group_id 非整数 400", r.status_code == 400 and "整数" in resp_text(r),
              str(r.status_code))
        r = cli.get("/api/watchlist?group_id=999999")
        check("group_id 不存在 400", r.status_code == 400 and "不存在" in resp_text(r),
              str(r.status_code))

        # 轻量轮询
        r = cli.get("/api/watchlist/quotes")
        body = r.get_json() or {}
        check("GET /api/watchlist/quotes 200", r.status_code == 200, str(r.status_code))
        q0 = next(x for x in body["items"] if x["code"] == HFQ[1])
        check("轻量轮询只回价格字段 + 口径元数据（20 个）", len(q0) == 20, str(len(q0)))
        check("轻量轮询不含预测/分组/估值",
              not any(k in q0 for k in ("pred_direction", "group_ids", "pe_ttm", "pos_52w")))

        # PATCH
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"note": "改备注"})
        check("PATCH 备注 200", r.status_code == 200
              and (r.get_json() or {})["item"]["note"] == "改备注", resp_text(r)[:90])
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"group_ids": [g3["id"]]})
        check("PATCH 分组全量替换", (r.get_json() or {})["item"]["group_ids"] == [g3["id"]],
              resp_text(r)[:90])
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"group_ids": []})
        check("PATCH 空分组回落默认", (r.get_json() or {})["item"]["group_ids"] == [DEF])
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"sort_order": 7})
        check("PATCH 排序 200", (r.get_json() or {})["item"]["sort_order"] == 7)
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"group_ids": "x"})
        check("PATCH group_ids 非数组 400", r.status_code == 400, str(r.status_code))
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"note": 1})
        check("PATCH note 非字符串 400", r.status_code == 400, str(r.status_code))
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"sort_order": "abc"})
        check("PATCH sort_order 非整数 400", r.status_code == 400, str(r.status_code))
        r = cli.patch("/api/watchlist/999999", headers=H, json={"note": "x"})
        check("PATCH 不存在自选 404", r.status_code == 404, str(r.status_code))
        r = cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"group_ids": [999999]})
        check("PATCH 分组不存在 400", r.status_code == 400, str(r.status_code))

        # 批量
        r = cli.post("/api/watchlist/batch", headers=H,
                     json={"action": "add_to_group", "ids": [wid1, wid2], "group_id": g3["id"]})
        check("批量加入分组 200", r.status_code == 200 and "已加入分组" in resp_text(r),
              resp_text(r)[:90])
        r = cli.post("/api/watchlist/batch", headers=H,
                     json={"action": "remove_from_group", "ids": [wid2], "group_id": g3["id"]})
        check("批量移出分组 200 且提示兜底",
              r.status_code == 200 and "回落默认分组" in resp_text(r), resp_text(r)[:110])
        for body_in, kw in (
            ({"action": "bogus", "ids": [wid1]}, "action 需为"),
            ({"action": "delete", "ids": []}, "ids 必须是非空数组"),
            ({"action": "delete", "ids": "x"}, "ids 必须是非空数组"),
            ({"action": "delete", "ids": list(range(1, 502))}, "单次批量最多 500 条"),
            ({"action": "delete", "ids": ["abc"]}, "ids 必须全部是整数"),
            ({"action": "add_to_group", "ids": [wid1]}, "该操作需要 group_id"),
            ({"action": "add_to_group", "ids": [wid1], "group_id": 999999}, "不存在"),
        ):
            r = cli.post("/api/watchlist/batch", headers=H, json=body_in)
            check(f"批量校验拒绝（{kw}）400",
                  r.status_code == 400 and kw in resp_text(r),
                  f"{r.status_code} {resp_text(r)[:90]}")

        # 分组 API
        r = cli.get("/api/groups")
        body = r.get_json() or {}
        check("GET /api/groups 200", r.status_code == 200, str(r.status_code))
        check("默认组置顶且带 is_default/count",
              body["items"][0]["id"] == DEF and body["items"][0]["is_default"] is True
              and "count" in body["items"][0], str(body["items"][0]))
        r = cli.post("/api/groups", headers=H, json={"name": "API 新组"})
        check("POST /api/groups 201", r.status_code == 201 and "已创建" in resp_text(r),
              resp_text(r)[:90])
        gid_new = (r.get_json() or {})["group"]["id"]
        r = cli.post("/api/groups", headers=H, json={"name": "API 新组"})
        check("重名 400", r.status_code == 400 and "已存在" in resp_text(r), str(r.status_code))
        r = cli.post("/api/groups", headers=H, json={"name": ""})
        check("空名 400", r.status_code == 400, str(r.status_code))
        r = cli.patch(f"/api/groups/{gid_new}", headers=H, json={"name": "API 改名"})
        check("PATCH 分组改名 200", r.status_code == 200
              and (r.get_json() or {})["group"]["name"] == "API 改名", resp_text(r)[:90])
        r = cli.patch(f"/api/groups/{gid_new}", headers=H, json={"sort_order": 5})
        check("PATCH 分组排序 200", (r.get_json() or {})["group"]["sort_order"] == 5)
        r = cli.patch(f"/api/groups/{gid_new}", headers=H, json={"name": 1})
        check("PATCH name 非字符串 400", r.status_code == 400, str(r.status_code))
        r = cli.patch(f"/api/groups/{gid_new}", headers=H, json={"sort_order": "x"})
        check("PATCH sort_order 非整数 400", r.status_code == 400, str(r.status_code))
        r = cli.patch("/api/groups/999999", headers=H, json={"name": "x"})
        check("PATCH 不存在分组 404", r.status_code == 404, str(r.status_code))
        r = cli.get(f"/api/groups/{gid_new}/stocks")
        check("GET 组内个股（空组）200 且 items=[]",
              r.status_code == 200 and (r.get_json() or {}).get("items") == [], str(r.status_code))
        r = cli.get("/api/groups/999999/stocks")
        check("GET 不存在分组个股 404", r.status_code == 404, str(r.status_code))
        r = cli.delete(f"/api/groups/{DEF}", headers=H)
        check("DELETE 默认组 400", r.status_code == 400 and "默认分组不可删除" in resp_text(r),
              resp_text(r)[:90])
        r = cli.delete("/api/groups/999999", headers=H)
        check("DELETE 不存在分组 404", r.status_code == 404, str(r.status_code))

        # 删组：自选保留 + 回落
        cli.patch(f"/api/watchlist/{wid2}", headers=H, json={"group_ids": [gid_new]})
        r = cli.delete(f"/api/groups/{gid_new}", headers=H)
        check("DELETE 分组 200 且说明自选保留",
              r.status_code == 200 and "自选记录保留" in resp_text(r), resp_text(r)[:110])
        check("DELETE 分组提示兜底回落", "回落默认分组" in resp_text(r), resp_text(r)[:110])
        check("删组后自选仍在", D.get_watch_item(wid2) is not None)
        check("删组后回落默认组", D.get_watch_item(wid2)["group_ids"] == [DEF],
              str(D.get_watch_item(wid2)["group_ids"]))

        # 组内个股（非空）
        cli.patch(f"/api/watchlist/{wid1}", headers=H, json={"group_ids": [g3["id"]]})
        cache.clear()
        r = cli.get(f"/api/groups/{g3['id']}/stocks")
        body = r.get_json() or {}
        check("GET 组内个股（非空）200", r.status_code == 200, str(r.status_code))
        check("组内个股带 group 元信息与行情",
              (body.get("group") or {}).get("id") == g3["id"]
              and len(body.get("items") or []) == 1
              and body["items"][0]["price"] == 1524.11, str(body.get("group")))

        # 删自选
        r = cli.delete(f"/api/watchlist/{wid2}", headers=H)
        check("DELETE 自选 200", r.status_code == 200 and "已删除自选" in resp_text(r),
              resp_text(r)[:90])
        r = cli.delete("/api/watchlist/999999", headers=H)
        check("DELETE 不存在自选 404", r.status_code == 404, str(r.status_code))
        r = cli.post("/api/watchlist/batch", headers=H,
                     json={"action": "delete", "ids": [wid1]})
        check("批量删除 200", r.status_code == 200 and "已删除 1 条自选" in resp_text(r),
              resp_text(r)[:90])
        check("批量删除后池空", D.list_watchlist() == [])
    finally:
        WQ._fetch_raw = orig_raw
        WQ.SS.any_trading = orig_any
        WQ.EM.fetch_week52 = orig_w52_api

    clean(D)
    # 清完再播种默认组，让测试库回到可用状态
    D.ensure_default_watch_group()

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
