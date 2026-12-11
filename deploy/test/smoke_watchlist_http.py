#!/usr/bin/env python3
"""M2 自选池 —— 真实 HTTP 联调（生产库，非 mock、非 test client）

与 verify_watchlist.py 的分工：
- verify_watchlist.py：**zstock_test 库** + Flask test client + monkeypatch 外网，
  验逻辑分支与口径硬约束（可造 hfq/none/港股三种夹具）
- 本脚本：**真实运行的服务 + 生产库 + 真实腾讯行情**，验部署后的端到端链路
  （镜像内代码是否到位、cookie/CSRF 是否通、外网快照是否真拿到、K 线口径是否被污染）

安全约束：
- 只在 `watchlist / watch_groups / watchlist_groups` 三张表里造数据，**绝不碰 klines/predictions 等业务表**
- 开始前记录三表基线，结束时按 id 精确删除本次造的记录，并复核回到基线（默认分组是播种数据，保留）
- 任一步失败也会走清理（try/finally），失败即非 0 退出

用法（容器内跑，凭据直接取环境变量，不落盘）：
    MSYS_NO_PATHCONV=1 docker compose exec -T web python deploy/test/smoke_watchlist_http.py
可选环境变量：
    SF_SMOKE_BASE   默认 http://127.0.0.1:8501
    SF_ADMIN_USER / SF_ADMIN_PASSWORD  默认读容器 env
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from services.providers import eastmoney as EM  # noqa: E402

BASE = os.environ.get("SF_SMOKE_BASE", "http://127.0.0.1:8501").rstrip("/")
USER = os.environ.get("SF_ADMIN_USER", "admin")
PWD = os.environ.get("SF_ADMIN_PASSWORD", "")

# 容器出网走代理，但**回环必须直连**（NO_PROXY 已含 127.0.0.1；这里显式清空更稳）
S = requests.Session()
S.trust_env = False
CSRF = ""

PASS, FAIL = 0, 0
FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> bool:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK]   {label}" + (f"  → {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILURES.append(f"{label}｜{detail}")
        print(f"  [FAIL] {label}  → {detail}")
    return ok


def call(method: str, path: str, body=None, csrf: bool = True, timeout: int = 40):
    headers = {}
    if csrf and CSRF:
        headers["X-CSRF-Token"] = CSRF
    r = S.request(method, BASE + path, json=body, headers=headers, timeout=timeout)
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        data = {"_raw": r.text[:300]}
    return r.status_code, data


def msg(data) -> str:
    return str(data.get("message") or data.get("error") or "")


def section(t: str):
    print(f"\n{t}")


# ============================================================
# 生产库只读基线（清理复核用）
# ============================================================
import db as D  # noqa: E402


def snapshot() -> dict:
    with D.get_conn() as c:
        return {
            "watchlist": {r["id"] for r in D._rows(D._exec(c, "SELECT id FROM watchlist"))},
            "groups": {r["id"] for r in D._rows(D._exec(c, "SELECT id FROM watch_groups"))},
            "links": {(r["watch_id"], r["group_id"])
                      for r in D._rows(D._exec(c, "SELECT watch_id, group_id FROM watchlist_groups"))},
        }


def kline_truth(code: str, market: str) -> dict:
    """独立从库里取 K 线真值（不走被测服务），用于交叉核对衍生字段口径。"""
    with D.get_conn() as c:
        rows = D._rows(D._exec(c, """
            SELECT `date`, close, high, low, volume, fq_type FROM klines
             WHERE code=%s AND market=%s ORDER BY `date` DESC LIMIT 260""", (code, market)))
    rows = rows[::-1]
    if not rows:
        return {}
    closes = [float(r["close"]) for r in rows]
    highs = [float(r["high"]) for r in rows if r["high"] is not None]
    lows = [float(r["low"]) for r in rows if r["low"] is not None]
    vols = [float(r["volume"]) for r in rows if r["volume"] is not None]
    win_c, win_h, win_l = closes[-250:], highs[-250:], lows[-250:]
    out = {"as_of": str(rows[-1]["date"]), "fq": (rows[-1]["fq_type"] or ""),
           "n": len(rows), "close_hi": max(win_c), "close_lo": min(win_c),
           "high_hi": max(win_h) if win_h else None, "low_lo": min(win_l) if win_l else None}
    out["pos_close"] = (round((closes[-1] - out["close_lo"]) /
                              (out["close_hi"] - out["close_lo"]) * 100, 1)
                        if out["close_hi"] > out["close_lo"] else 50.0)
    if len(vols) >= 20:
        out["vol_ratio"] = round((sum(vols[-5:]) / 5) / (sum(vols[-20:]) / 20), 2)
    if len(closes) >= 6:
        out["chg_5d"] = round((closes[-1] / closes[-6] - 1) * 100, 2)
    if len(closes) >= 21:
        out["chg_20d"] = round((closes[-1] / closes[-21] - 1) * 100, 2)
    return out


def main() -> int:
    global CSRF
    # 自建临时账号：生产 admin 口令可能已在页面内改过（库是唯一权威，
    # 环境变量不再匹配），不能靠 env 口令登录，更不该重置真实管理员口令。
    import db as D  # noqa: E402
    smoke_user, smoke_pw = "__smoke_watch__", "SmokeWatch_2026_pwd"

    def drop_smoke_user():
        try:
            with D.get_conn() as conn:
                D._exec(conn, "DELETE FROM users WHERE username=%s", (smoke_user,))
        except Exception as e:  # noqa: BLE001
            print(f"  [警告] 临时账号清理失败，请手工删除 {smoke_user}：{e}")

    drop_smoke_user()
    D.upsert_user(smoke_user, D._hash_password(smoke_pw),
                  note="自选联调临时账号（脚本结束自动删除）", must_change=0)

    base = snapshot()
    # **生产库可能已有用户真实自选**（不是空池）。所有数量断言必须按
    # 「基线 + 本次造数」算相对量，写死绝对数字会把用户数据误判成失败。
    N0 = len(base["watchlist"])
    print(f"基线：watchlist={N0} 条 / groups={len(base['groups'])} 个 "
          f"/ links={len(base['links'])} 条")
    new_w: list[int] = []
    new_g: list[int] = []

    try:
        # ---------- A. 鉴权与默认分组 ----------
        section("A. 登录 / 默认分组播种 / 空池")
        sc, d = call("GET", "/api/watchlist", csrf=False)
        check("未登录 GET /api/watchlist → 401", sc == 401, str(sc))
        sc, d = call("POST", "/api/login",
                     {"username": smoke_user, "password": smoke_pw}, csrf=False)
        if not check("登录成功（临时账号）", sc == 200 and d.get("ok"), f"{sc} {msg(d)}"):
            return 1
        CSRF = d.get("csrf_token") or ""
        check("拿到 csrf_token", len(CSRF) == 32, f"len={len(CSRF)}")

        sc, d = call("GET", "/api/groups")
        groups = d.get("items", [])
        default = next((g for g in groups if g.get("is_default")), None)
        check("GET /api/groups 200", sc == 200, str(sc))
        check("默认分组已播种且置顶", bool(default) and groups[0]["id"] == default["id"],
              json.dumps(groups, ensure_ascii=False)[:160])
        gid_default = default["id"] if default else 0

        sc, d = call("GET", "/api/watchlist")
        if N0 == 0:
            check("空池不打外网（fetched_at=None / is_stale=False）",
                  sc == 200 and d.get("total") == 0 and d.get("fetched_at") is None
                  and d.get("is_stale") is False,
                  json.dumps({k: d.get(k) for k in ("total", "fetched_at", "is_stale")},
                             ensure_ascii=False))
        else:
            # 生产已有用户自选：此时**应该**打外网，断言改为「基线未被污染」
            check(f"起始池=基线 {N0} 条（用户真实数据，非空池）",
                  sc == 200 and d.get("total") == N0,
                  json.dumps({k: d.get(k) for k in ("total", "fetched_at")},
                             ensure_ascii=False))

        # ---------- B. 添加自选：名称取主数据 + 真实行情 ----------
        section("B. 添加自选（主数据名称 / 真实快照 / 衍生口径）")
        sc, d = call("POST", "/api/watchlist", {"code": "600519", "market": "SH"})
        w1 = (d.get("item") or {}).get("id")
        if check("POST 添加 600519.SH → 201", sc == 201 and bool(w1), f"{sc} {msg(d)}"):
            new_w.append(w1)
        check("名称自动取自主数据（贵州茅台，未传 name）",
              (d.get("item") or {}).get("name") == "贵州茅台", str((d.get("item") or {}).get("name")))
        check("缺省落默认分组", (d.get("item") or {}).get("group_ids") == [gid_default],
              str((d.get("item") or {}).get("group_ids")))

        sc, d = call("GET", "/api/watchlist")
        items = d.get("items", [])
        it = next((x for x in items if x["code"] == "600519"), {})
        check("GET /api/watchlist 返回该标的", bool(it), str(sc))
        check("真实快照已拿到（has_quote=True）", it.get("has_quote") is True, str(it.get("has_quote")))
        price = it.get("price")
        check("现价为正且量级合理（茅台 100~5000）",
              isinstance(price, (int, float)) and 100 < price < 5000, str(price))
        check("快照时间非空", bool(it.get("quote_time")), str(it.get("quote_time")))
        check("is_stale=False（外网通）", d.get("is_stale") is False, str(d.get("is_stale")))
        check("刷新元信息齐全（fetched_at / next_refresh_sec / trading）",
              bool(d.get("fetched_at")) and d.get("next_refresh_sec") in (5, 30)
              and isinstance(d.get("trading"), bool),
              json.dumps({k: d.get(k) for k in ("fetched_at", "next_refresh_sec", "trading")},
                         ensure_ascii=False))
        # 振幅自洽：(high-low)/prev_close
        hi, lo, prev = it.get("high"), it.get("low"), it.get("prev_close")
        exp_amp = round((hi - lo) / prev * 100, 2) if hi and lo and prev else None
        check("振幅 = (最高-最低)/昨收×100", exp_amp is not None
              and abs(it.get("amplitude", -1) - exp_amp) < 0.011,
              f"{it.get('amplitude')} vs {exp_amp}")
        chg = it.get("change_pct")
        exp_chg = round((price - prev) / prev * 100, 2) if price and prev else None
        check("涨跌幅与现价/昨收自洽", exp_chg is not None and abs(chg - exp_chg) < 0.02,
              f"{chg} vs {exp_chg}")
        check("涨速恒 None（无可靠分钟级源，不估算）", it.get("speed") is None, str(it.get("speed")))
        check("实时字段齐全（量/额/换手/市值/PE/PB）",
              all(k in it for k in ("volume", "amount_wan", "turnover",
                                    "mcap_float_yi", "mcap_yi", "pe_ttm", "pb")),
              ",".join(k for k in ("volume", "amount_wan", "turnover", "pe_ttm", "pb")
                       if it.get(k) is None) or "全部有值")

        # 库内 K 线真值只用于"与库内 hfq 交叉核对"这几条；缺基准时只跳过它们，
        # 其余 52 周口径断言照常执行（不能因为库里没这只票就整块不验）
        truth = kline_truth("600519", "SH")
        w52h, w52l = it.get("w52_high"), it.get("w52_low")
        if not truth:
            print("   [跳过] 库内无 600519 K 线，仅跳过「与库内 hfq 交叉核对」两条"
                  "（先跑 deploy/backfill_klines.py --codes 600519.SH）")
        else:
            check("库内 K 线为后复权（hfq）", truth.get("fq") == "hfq", str(truth.get("fq")))
            check("derived_as_of = 库内最后交易日（T-1 口径如实标注）",
                  it.get("derived_as_of") == truth.get("as_of"),
                  f"{it.get('derived_as_of')} vs {truth.get('as_of')}")
            # --- 52 周口径硬断言（2026-12-09 修正）---
            # 库内 hfq 高点 ~10430，现价 ~1520。52 周高低必须是**前复权**（与现价同量级），
            # 绝不能把 hfq 值摆到现价旁边。独立取东财 f174/f175 作真值交叉核对。
            check("**52周高不是库内 hfq 值**（口径未污染）",
                  w52h is not None and abs(w52h - truth["close_hi"]) > 1000,
                  f"接口 {w52h} vs 库内hfq {truth['close_hi']}")
        check("52周高低非空（A 股走东财 f174/f175）",
              w52h is not None and w52l is not None, f"{w52h}/{w52l}")
        check("52周高与现价同量级（0.5~3 倍现价）",
              w52h is not None and price and 0.5 * price < w52h < 3 * price,
              f"{w52h} vs 现价 {price}")
        check("52周低 ≤ 现价 ≤ 52周高 的合理包络（允许现价创新高/新低）",
              w52l is not None and w52h is not None and w52l <= w52h,
              f"{w52l} ≤ {w52h}")
        em_truth = EM.fetch_week52("SH", "600519")
        check("52周高低与东财独立取值逐值一致",
              bool(em_truth) and w52h is not None
              and abs(w52h - em_truth["high"]) < 0.02
              and abs(w52l - em_truth["low"]) < 0.02,
              f"接口 {w52h}/{w52l} vs 东财 {em_truth.get('high')}/{em_truth.get('low')}")
        check("52周来源标东方财富（A 股快照无此字段）",
              it.get("w52_source") == "东方财富", str(it.get("w52_source")))
        if w52h and w52l and w52h > w52l and price:
            exp_pos = round((price - w52l) / (w52h - w52l) * 100, 1)
            check("52周位置 = (现价-低)/(高-低)，三者同口径",
                  abs(it["pos_52w"] - exp_pos) < 0.051, f"{it['pos_52w']} vs {exp_pos}")
        check("52周位置落在合理区间 [0,100]（不是 -300% 这种假数）",
              isinstance(it.get("pos_52w"), (int, float)) and 0 <= it["pos_52w"] <= 100,
              str(it.get("pos_52w")))
        if truth:
            check("量比与库内 K 线独立算值一致",
                  it.get("vol_ratio") is not None and truth.get("vol_ratio") is not None
                  and abs(it["vol_ratio"] - truth["vol_ratio"]) < 1e-6,
                  f"{it.get('vol_ratio')} vs {truth.get('vol_ratio')}")
            check("5日涨幅一致", abs((it.get("chg_5d") or -999) - truth["chg_5d"]) < 1e-6,
                  f"{it.get('chg_5d')} vs {truth['chg_5d']}")
            check("20日涨幅一致", abs((it.get("chg_20d") or -999) - truth["chg_20d"]) < 1e-6,
                  f"{it.get('chg_20d')} vs {truth['chg_20d']}")
        else:
            print("   [跳过] 量比 / 5日涨幅 / 20日涨幅 与库内 K 线交叉核对：无基准数据")
        check("预测联动字段存在（不在当期池则为 None）",
              all(k in it for k in ("pred_direction", "pred_confidence", "pred_score")),
              json.dumps({k: it.get(k) for k in ("pred_direction", "pred_confidence", "pred_score")},
                         ensure_ascii=False))
        check("内部字段不外泄（_kline_fq/_kline_close）",
              "_kline_fq" not in it and "_kline_close" not in it, "")

        # ---------- C. 分组 CRUD + D8 多分组 ----------
        section("C. 自定义分组 + D8 多对多")
        gname = f"联调核心持仓{int(time.time()) % 100000}"
        sc, d = call("POST", "/api/groups", {"name": gname})
        g1 = (d.get("group") or {}).get("id")
        if check("建组 → 201", sc == 201 and bool(g1), f"{sc} {msg(d)}"):
            new_g.append(g1)
        sc, d = call("POST", "/api/groups", {"name": gname})
        check("重名建组 → 400", sc == 400 and "已存在" in msg(d), f"{sc} {msg(d)}")
        sc, d = call("POST", "/api/groups", {"name": "  "})
        check("空组名 → 400", sc == 400, f"{sc} {msg(d)}")

        sc, d = call("POST", "/api/watchlist", {"code": "00700", "market": "HK",
                                                "group_ids": [g1]})
        w2 = (d.get("item") or {}).get("id")
        if check("港股 00700 加入自定义组 → 201", sc == 201 and bool(w2), f"{sc} {msg(d)}"):
            new_w.append(w2)
        check("港股名称取主数据（腾讯控股）",
              (d.get("item") or {}).get("name") == "腾讯控股", str((d.get("item") or {}).get("name")))
        check("港股只属自定义组（未落默认）",
              (d.get("item") or {}).get("group_ids") == [g1],
              str((d.get("item") or {}).get("group_ids")))

        # 幂等：同标的再加一次到另一个组 → 不新建记录，分组合并
        sc, d = call("POST", "/api/watchlist", {"code": "00700", "market": "HK",
                                                "group_ids": [gid_default]})
        check("重复添加幂等（id 不变）", (d.get("item") or {}).get("id") == w2,
              f"{(d.get('item') or {}).get('id')} vs {w2}")
        check("**D8 分组合并**（同属默认+自定义两组）",
              sorted((d.get("item") or {}).get("group_ids") or []) == sorted([g1, gid_default]),
              str((d.get("item") or {}).get("group_ids")))
        sc, d = call("GET", "/api/watchlist")
        check(f"自选总数={N0}+2（幂等未产生重复记录）",
              d.get("total") == N0 + 2, f"{d.get('total')} 期望 {N0 + 2}")

        # 港股 52 周：快照自带不复权高低，优先于库内 hfq K 线
        it_hk = next((x for x in d.get("items", []) if x["code"] == "00700"), {})
        truth_hk = kline_truth("00700", "HK")
        check("港股快照拿到行情", it_hk.get("has_quote") is True, str(it_hk.get("has_quote")))
        hk_price = it_hk.get("price")
        check("港股 52周高低取快照值（不等于库内 hfq 高点）",
              it_hk.get("w52_high") is not None
              and abs(it_hk["w52_high"] - (truth_hk.get("close_hi") or 0)) > 1,
              f"快照 {it_hk.get('w52_high')} vs 库内hfq {truth_hk.get('close_hi')}")
        check("港股 52周来源标腾讯（快照自带，零额外请求）",
              it_hk.get("w52_source") == "腾讯财经", str(it_hk.get("w52_source")))
        check("港股 52周高与现价同量级",
              it_hk.get("w52_high") and hk_price
              and 0.5 * hk_price < it_hk["w52_high"] < 5 * hk_price,
              f"{it_hk.get('w52_high')} vs 现价 {hk_price}")
        if it_hk.get("w52_high") and it_hk.get("w52_low") and hk_price:
            exp = round((hk_price - it_hk["w52_low"]) /
                        (it_hk["w52_high"] - it_hk["w52_low"]) * 100, 1)
            check("港股位置用现价算（同口径）", abs(it_hk["pos_52w"] - exp) < 0.051,
                  f"{it_hk['pos_52w']} vs {exp}")
        check("港股 5/20 日涨幅仍取 K 线（比值不受复权影响）",
              it_hk.get("chg_5d") is not None
              and abs(it_hk["chg_5d"] - truth_hk["chg_5d"]) < 1e-6,
              f"{it_hk.get('chg_5d')} vs {truth_hk.get('chg_5d')}")

        # 分组筛选
        sc, d = call("GET", f"/api/watchlist?group_id={g1}")
        check("按组筛选只回组内标的", sc == 200 and d.get("total") == 1
              and d["items"][0]["code"] == "00700", f"{sc} total={d.get('total')}")
        sc, d = call("GET", f"/api/groups/{g1}/stocks")
        check("GET /api/groups/<id>/stocks 带 group 元信息",
              sc == 200 and (d.get("group") or {}).get("count") == 1, f"{sc} {msg(d)}")
        sc, d = call("GET", "/api/watchlist?group_id=999999")
        check("不存在的组筛选 → 400", sc == 400, f"{sc} {msg(d)}")
        sc, d = call("GET", "/api/watchlist?group_id=abc")
        check("非法 group_id → 400", sc == 400 and "整数" in msg(d), f"{sc} {msg(d)}")
        sc, d = call("GET", "/api/groups/999999/stocks")
        check("不存在的组取个股 → 404", sc == 404, f"{sc} {msg(d)}")

        # ---------- D. 兜底规则（§6.2.2） ----------
        section("D. 兜底规则：移出全部分组回落默认 / 删组不删自选 / 默认组不可删")
        sc, d = call("PATCH", f"/api/watchlist/{w1}", {"group_ids": [g1]})
        check("茅台改为只属自定义组", sorted((d.get("item") or {}).get("group_ids") or []) == [g1],
              str((d.get("item") or {}).get("group_ids")))
        sc, d = call("POST", "/api/watchlist/batch",
                     {"action": "remove_from_group", "ids": [w1], "group_id": g1})
        check("移出唯一分组 → fallback=1", sc == 200 and d.get("fallback") == 1,
              f"{sc} {json.dumps(d, ensure_ascii=False)[:120]}")
        sc, d = call("GET", f"/api/watchlist?group_id={gid_default}")
        check("茅台已回落默认分组", any(x["id"] == w1 for x in d.get("items", [])),
              str([x["code"] for x in d.get("items", [])]))

        sc, d = call("PATCH", f"/api/watchlist/{w1}", {"group_ids": []})
        check("PATCH group_ids=[] 也回落默认（不是变无组）",
              (d.get("item") or {}).get("group_ids") == [gid_default],
              str((d.get("item") or {}).get("group_ids")))
        sc, d = call("PATCH", f"/api/watchlist/{w1}", {"group_ids": [g1, gid_default]})
        check("PATCH 全量替换为两组",
              sorted((d.get("item") or {}).get("group_ids") or []) == sorted([g1, gid_default]),
              str((d.get("item") or {}).get("group_ids")))

        sc, d = call("DELETE", f"/api/groups/{gid_default}")
        check("删默认分组 → 400", sc == 400 and "默认分组不可删除" in msg(d), f"{sc} {msg(d)}")

        # 让港股只属自定义组，再删组 → 自选保留 + 回落
        sc, d = call("PATCH", f"/api/watchlist/{w2}", {"group_ids": [g1]})
        sc, d = call("DELETE", f"/api/groups/{g1}")
        check("删自定义组 → 200 且 fallback≥1", sc == 200 and (d.get("fallback") or 0) >= 1,
              f"{sc} {json.dumps(d, ensure_ascii=False)[:140]}")
        if g1 in new_g:
            new_g.remove(g1)   # 已删，清理时不用再删
        sc, d = call("GET", "/api/watchlist")
        check("**删组不删自选**（本次造的两条都还在）",
              d.get("total") == N0 + 2, f"{d.get('total')} 期望 {N0 + 2}")
        # 只校验本次造的两只；用户原有自选的分组不该被本脚本改动或断言
        mine = [x for x in d.get("items", []) if x["id"] in new_w]
        check("删组后本次两只都回落默认组",
              len(mine) == 2 and all(x["group_ids"] == [gid_default] for x in mine),
              str([(x["code"], x["group_ids"]) for x in mine]))

        # ---------- E. 轻量轮询 + 备注/排序 ----------
        section("E. 轻量轮询（5s 刷新）/ 备注 / 排序 / 批量")
        sc, d = call("GET", "/api/watchlist/quotes")
        qitems = d.get("items", [])
        check("GET /api/watchlist/quotes 200", sc == 200 and len(qitems) == N0 + 2,
              f"{sc} {len(qitems)} 期望 {N0 + 2}")
        # 字段契约按本次造的标的验（用户原有标的可能无行情，字段集合一致但值不同）
        qitems = [x for x in qitems if x["id"] in new_w] or qitems
        want = {"id", "code", "market", "price", "prev_close", "open", "change", "change_pct",
                "high", "low", "amplitude", "volume", "amount_wan", "turnover",
                "quote_time", "has_quote",
                # §6.3：币种/单位是口径元数据，轮询必须带，
                # 否则首屏标了 $ 与「万美元」，5s 后覆盖成裸数字，口径来回跳
                "currency", "volume_unit", "amount_unit", "mcap_unit"}
        got = set(qitems[0].keys()) if qitems else set()
        check("轻量轮询恰好 20 个字段（16 价格类 + 4 口径元数据，不背全量 43 字段）",
              got == want, f"多={sorted(got - want)} 少={sorted(want - got)}")
        check("轮询带刷新元信息", d.get("next_refresh_sec") in (5, 30)
              and isinstance(d.get("trading"), bool) and "is_stale" in d,
              json.dumps({k: d.get(k) for k in ("next_refresh_sec", "trading", "is_stale")},
                         ensure_ascii=False))
        full = {x["id"]: x for x in call("GET", "/api/watchlist")[1].get("items", [])}
        check("轮询价格与全量接口一致",
              all(abs((q.get("price") or 0) - (full.get(q["id"], {}).get("price") or 0)) < 1e-9
                  for q in qitems), "")

        sc, d = call("PATCH", f"/api/watchlist/{w1}",
                     {"note": "联调备注-长期观察", "sort_order": 0})
        check("PATCH 备注/排序生效", sc == 200 and (d.get("item") or {}).get("note") == "联调备注-长期观察"
              and (d.get("item") or {}).get("sort_order") == 0, f"{sc} {msg(d)}")
        sc, d = call("GET", "/api/watchlist")
        check("排序生效（茅台置顶）", d["items"][0]["id"] == w1,
              str([x["code"] for x in d.get("items", [])]))
        check("备注在列表页回显",
              next(x for x in d["items"] if x["id"] == w1).get("note") == "联调备注-长期观察", "")
        sc, d = call("PATCH", f"/api/watchlist/{w1}", {"sort_order": "abc"})
        check("非法 sort_order → 400", sc == 400, f"{sc} {msg(d)}")
        sc, d = call("PATCH", "/api/watchlist/999999", {"note": "x"})
        check("改不存在的自选 → 404", sc == 404, f"{sc} {msg(d)}")

        sc, d = call("POST", "/api/watchlist/batch", {"action": "nope", "ids": [w1]})
        check("非法批量 action → 400", sc == 400, f"{sc} {msg(d)}")
        sc, d = call("POST", "/api/watchlist/batch", {"action": "delete", "ids": []})
        check("空 ids → 400", sc == 400, f"{sc} {msg(d)}")
        sc, d = call("POST", "/api/watchlist/batch", {"action": "add_to_group", "ids": [w1]})
        check("add_to_group 缺 group_id → 400", sc == 400, f"{sc} {msg(d)}")
        sc, d = call("POST", "/api/watchlist", {"code": "600519", "market": "XX"})
        check("非法市场 → 400", sc == 400 and "不支持的市场" in msg(d), f"{sc} {msg(d)}")
        sc, d = call("POST", "/api/watchlist", {"code": "", "market": "SH"})
        check("空 code → 400", sc == 400, f"{sc} {msg(d)}")

        # CSRF：不带 token 的写操作必须 403
        sc, d = call("POST", "/api/watchlist", {"code": "000001", "market": "SZ"}, csrf=False)
        check("写操作缺 CSRF → 403", sc == 403 and d.get("error") == "csrf", f"{sc} {msg(d)}")

        # ---------- F. 删除 ----------
        section("F. 删除（单条 / 批量 / 关联级联）")
        sc, d = call("POST", "/api/watchlist/batch", {"action": "delete", "ids": [w1]})
        check("批量删除 → affected=1", sc == 200 and d.get("affected") == 1,
              f"{sc} {json.dumps(d, ensure_ascii=False)[:120]}")
        if w1 in new_w:
            new_w.remove(w1)
        sc, d = call("DELETE", f"/api/watchlist/{w1}")
        check("重复删除 → 404（幂等语义明确）", sc == 404, f"{sc} {msg(d)}")
        sc, d = call("DELETE", f"/api/watchlist/{w2}")
        check("单条删除 → 200", sc == 200, f"{sc} {msg(d)}")
        if w2 in new_w:
            new_w.remove(w2)
        with D.get_conn() as c:
            left = D._rows(D._exec(c, "SELECT * FROM watchlist_groups WHERE watch_id IN (%s,%s)",
                                   (w1, w2)))
        check("删自选后分组关联被级联清空", not left, str(left))

    finally:
        # ---------- 清理：精确删本次造的数据，复核回到基线 ----------
        section("Z. 联调数据清理与基线复核")
        for wid in list(new_w):
            try:
                D.delete_watchlist(wid)
            except Exception as e:  # noqa: BLE001
                print(f"  [清理] 删自选 {wid} 失败: {e}")
        for gid in list(new_g):
            try:
                D.delete_watch_group(gid)
            except Exception as e:  # noqa: BLE001
                print(f"  [清理] 删分组 {gid} 失败: {e}")
        after = snapshot()
        check("watchlist 回到基线", after["watchlist"] == base["watchlist"],
              f"残留 {sorted(after['watchlist'] - base['watchlist'])}")
        check("watch_groups 回到基线（默认分组保留）", after["groups"] == base["groups"],
              f"残留 {sorted(after['groups'] - base['groups'])}")
        check("watchlist_groups 回到基线", after["links"] == base["links"],
              f"残留 {sorted(after['links'] - base['links'])}")
        try:
            call("POST", "/api/logout", {})
        except Exception:  # noqa: BLE001
            pass
        drop_smoke_user()

    print(f"\n{'=' * 60}\n真实 HTTP 联调：通过 {PASS} / 失败 {FAIL}")
    if FAILURES:
        print("失败明细：")
        for f in FAILURES:
            print("  - " + f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())