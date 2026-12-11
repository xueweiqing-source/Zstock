#!/usr/bin/env python3
"""§6.3 美股底座造数验收（测试库 + 合成源，不打真实外网）

与 smoke_us_market_http.py（真实端口 + 生产库 + 真实源）互补：
真实源受 IP 级限流/熔断影响，且生产自选池当前没有美股标的，
**「美股加自选 → 行情合成 → 轮询口径」这条写入链路无法用只读联调覆盖**。
这里用测试库造数 + 合成快照把它跑通，并锁死单位口径不回归。

覆盖：
A. 代码校验统一口径（db.valid_stock_code）：`.` `_` 放开、注入/超长仍拒
B. 腾讯 symbol 桥接：库内 `BRK_B` → `usBRK.B`；用户贴 `AAPL.OQ` → `usAAPL`
C. parse_quote 美股独立布局：PB=f51 / 股息率=f52 / 无涨跌停 / 币种 USD
D. **单位口径**：美股 股/万美元/亿美元；港股 股/万港元/亿港元；A 股 手/万元/亿元
   —— 合成串按真实抓包值构造，断言换算结果，防止再按 A 股单位套港美股
E. 美股 K 线路由：走东财、原生周/月不再二次聚合
F. 自选池全链路：加美股自选 → items 带币种/单位 → 预测字段 None → 轮询同样带口径
G. 个股 API：predicted=False 回落 master+quote，不编造评分；退市标的仍可查看

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_us_market.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_us_market.py")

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
    return json.dumps(r.get_json(silent=True) or {}, ensure_ascii=False)


# ---------------------------------------------------------------- 合成夹具
# 美股：库内落下划线（东财清单口径），腾讯只认点号
US_AAPL = ("US", "AAPL")
US_BRK = ("US", "BRK_B")
US_DELISTED = ("US", "ZZZQ")      # 退市标的：仍可查看，不因 status 被过滤掉
HK_TX = ("HK", "00700")
A_MAOTAI = ("SH", "600519")
FIX_CODES = (US_AAPL, US_BRK, US_DELISTED, HK_TX, A_MAOTAI)


def tencent_line(sym: str, fields: list) -> str:
    """构造腾讯原始响应行（v_usAAPL="200~苹果~..."）。"""
    return f'v_{sym}="' + "~".join(str(x) for x in fields) + '";'


def us_fields(name, raw_code, price, prev, open_, vol, amt, mc45, pb51, div52,
              hi52, lo52, name_en="Apple Inc."):
    """美股快照字段布局（长度 73，按 2026-12-10 真实抓包位置填）。

    关键位：f2=带后缀代码 f35=USD f36=成交量(股) f37=成交额(美元)
            f44/f45=市值(亿美元) f46=英文名 f48/f49=52周 f51=PB f52=股息率
    f58 是**另一个口径**（AAPL 34.61），旧代码误当 PB 用，这里故意填不同值做反证。
    """
    f = [""] * 73
    f[0] = "200"
    f[1] = name
    f[2] = raw_code
    f[3] = price
    f[4] = prev
    f[5] = open_
    f[6] = vol
    f[30] = "2026-12-09 16:00:01"
    f[31] = round(price - prev, 2)
    f[32] = round((price - prev) / prev * 100, 2)
    f[33] = price + 1.5
    f[34] = price - 4.0
    f[35] = "USD"
    f[36] = vol
    f[37] = amt
    f[38] = 0.22
    f[39] = 39.23          # PE
    f[44] = mc45
    f[45] = mc45
    f[46] = name_en
    f[47] = 8.98           # 旧代码误当股息率（真值在 f52）
    f[48] = hi52
    f[49] = lo52
    f[51] = pb51
    f[52] = div52
    f[58] = 34.61          # 旧代码误当 PB（真值在 f51）
    return f


# AAPL 真实抓包值（2026-12-09 收盘）：市值 51192.52 亿美元 = 5.12 万亿美元
AAPL_FIELDS = us_fields("苹果", "AAPL.OQ", 352.27, 354.05, 353.56,
                        31715296, 11144489792, 51192.51753, 45.67, 0.30,
                        360.83, 242.57)
BRK_FIELDS = us_fields("伯克希尔B", "BRK.B.N", 571.49, 570.00, 570.50,
                       3585549, 2049847037, 12141.41496, 1.59, "",
                       600.0, 400.0, name_en="Berkshire Hathaway B")
# 港股 00700 真实抓包：f37=5,211,396,745.59 HKD（元）、f45=31762.4101（亿港元）
HK_FIELDS = [""] * 78
HK_FIELDS[0] = "100"
HK_FIELDS[1] = "腾讯控股"
HK_FIELDS[2] = "00700"
HK_FIELDS[3] = 349.4
HK_FIELDS[4] = 347.6
HK_FIELDS[5] = 346.0
HK_FIELDS[6] = 14874352
HK_FIELDS[30] = "2026/12/10 16:08:39"
HK_FIELDS[31] = 1.8
HK_FIELDS[32] = 0.52
HK_FIELDS[33] = 354.0
HK_FIELDS[34] = 344.4
HK_FIELDS[36] = 14874352
HK_FIELDS[37] = 5211396745.590
HK_FIELDS[38] = 0.16
HK_FIELDS[39] = 12.76
HK_FIELDS[44] = 31762.4101
HK_FIELDS[45] = 31762.4101
HK_FIELDS[46] = "TENCENT"
HK_FIELDS[47] = 1.52
HK_FIELDS[48] = 633.7
HK_FIELDS[49] = 333.0
HK_FIELDS[58] = 2.25
# A 股 600519：f37=442491（万元）、f45=19070.24（亿元）、f36=28976（手）
A_FIELDS = [""] * 88
A_FIELDS[0] = "1"
A_FIELDS[1] = "贵州茅台"
A_FIELDS[2] = "600519"
A_FIELDS[3] = 1525.52
A_FIELDS[4] = 1523.0
A_FIELDS[5] = 1520.0
A_FIELDS[6] = 28976
A_FIELDS[30] = "20261210150000"
A_FIELDS[31] = 2.52
A_FIELDS[32] = 0.17
A_FIELDS[33] = 1530.0
A_FIELDS[34] = 1518.0
A_FIELDS[36] = 28976
A_FIELDS[37] = 442491
A_FIELDS[38] = 0.23
A_FIELDS[39] = 23.21
A_FIELDS[44] = 19070.24
A_FIELDS[45] = 19070.24
A_FIELDS[46] = 7.03          # A 股 PB 在 f46
A_FIELDS[47] = 1675.30       # A 股 f47 是涨停价，不是股息率
A_FIELDS[48] = 1370.70       # A 股 f48 是跌停价，不是 52 周低

FAKE_LINES = {
    "usAAPL": tencent_line("usAAPL", AAPL_FIELDS),
    "usBRK.B": tencent_line("usBRK.B", BRK_FIELDS),
    "hk00700": tencent_line("hk00700", HK_FIELDS),
    "sh600519": tencent_line("sh600519", A_FIELDS),
}


def fake_http_get(url, **kw):
    """腾讯批量快照替身：按 symbol 精确匹配，未登记的一律回 pv_none_match。

    **不做模糊匹配**：这样 `usBRK_B`（错误拼法）会真实取不到，
    能验出 symbol 桥接是否生效，而不是被宽松替身掩盖。
    """
    q = url.split("q=", 1)[-1] if "q=" in url else ""
    syms = [s for s in q.split(",") if s]
    out = []
    for s in syms:
        out.append(FAKE_LINES.get(s, f'v_{s}="1";'))
    return "\n".join(out)


def seed_master(D):
    D.upsert_stock_master([
        {"code": "AAPL", "market": "US", "name": "苹果", "name_pinyin": "PG",
         "name_en": "Apple Inc.", "currency": "USD", "industry": "消费电子",
         "status": "active", "is_hot": 1, "hot_rank": 10,
         "hot_source": "东财成交额榜", "list_date": "1980-12-12"},
        {"code": "BRK_B", "market": "US", "name": "伯克希尔哈撒韦-B",
         "name_pinyin": "BKXEHSW", "currency": "USD", "industry": "保险",
         "status": "active", "is_hot": 1, "hot_rank": 62,
         "hot_source": "东财成交额榜"},
        {"code": "ZZZQ", "market": "US", "name": "已退市验收标的",
         "name_pinyin": "YTSYSBD", "currency": "USD", "industry": "验收",
         "status": "delisted", "is_hot": 0},
        {"code": "00700", "market": "HK", "name": "腾讯控股", "name_pinyin": "TXKG",
         "currency": "HKD", "industry": "互联网", "status": "active", "is_hot": 0},
        {"code": "600519", "market": "SH", "name": "贵州茅台", "name_pinyin": "GZMT",
         "currency": "CNY", "industry": "白酒", "status": "active", "is_hot": 1,
         "hot_rank": 3},
    ])


def clean(D):
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM watchlist_groups")
        cur.execute("DELETE FROM watchlist")
        cur.execute("DELETE FROM watch_groups")
        for m, c in FIX_CODES:
            cur.execute("DELETE FROM stock_master WHERE code=%s AND market=%s", (c, m))
            cur.execute("DELETE FROM predictions WHERE code=%s AND market=%s", (c, m))


def main() -> int:  # noqa: PLR0915
    import db as D
    from services.providers import tencent as TX
    from services.providers import eastmoney as EM
    from services import providers as S
    from services import watchlist_quotes as WQ

    D.init_db()
    clean(D)
    seed_master(D)

    # ==========================================================
    print("\nA. 代码校验统一口径（db.valid_stock_code）")
    # ==========================================================
    for code in ("AAPL", "BRK_B", "BRK.B", "AAC_U", "SPY", "ABCDEFGHIJKL"):
        check(f"美股 {code} 合法", D.valid_stock_code("US", code))
    for code in ("AAPL'--", "A" * 13, "", "AAPL;DROP", "AAPL OR 1=1"):
        check(f"美股非法串被拒 {code[:12]!r}", not D.valid_stock_code("US", code))
    check("A 股仍按 8 位字母数字", D.valid_stock_code("SH", "600519"))
    check("A 股不放开点号（口径不外溢）", not D.valid_stock_code("SH", "600.519"))
    check("个股 API 与自选池共用同一函数",
          __import__("app.blueprints.stock", fromlist=["x"])._valid_code
          is D.valid_stock_code)
    check("市场枚举统一来源", D.VALID_MARKETS == ("SH", "SZ", "BJ", "HK", "US"))

    # ==========================================================
    print("\nB. 腾讯 symbol 桥接（下划线 ↔ 点号 / 剥交易所后缀）")
    # ==========================================================
    check("库内 BRK_B → usBRK.B", TX.to_tencent_symbol("US", "BRK_B") == "usBRK.B",
          TX.to_tencent_symbol("US", "BRK_B"))
    check("用户贴 AAPL.OQ → usAAPL", TX.to_tencent_symbol("US", "AAPL.OQ") == "usAAPL",
          TX.to_tencent_symbol("US", "AAPL.OQ"))
    check("SPY.AM（ARCA ETF）后缀被剥离",
          TX.to_tencent_symbol("US", "SPY.AM") == "usSPY",
          TX.to_tencent_symbol("US", "SPY.AM"))
    check("BRK.B 不被切成 BRK（A 类股价差千倍）",
          TX.us_strip_exchange("BRK.B") == ("BRK.B", None),
          str(TX.us_strip_exchange("BRK.B")))
    check("AAPL.OQ 后缀正确识别", TX.us_strip_exchange("AAPL.OQ") == ("AAPL", "OQ"))
    check("东财 secid：BRK_B 走下划线候选",
          "106.BRK_B" in EM._us_secid("BRK_B") or "105.BRK_B" in EM._us_secid("BRK_B"),
          str(EM._us_secid("BRK_B")))
    # 两种写法候选顺序/冗余度可以不同（点号写法多给几个兜底），
    # 但**必须都含有效的下划线 secid**，否则其中一种取不到数据。
    sb, su = EM._us_secid("BRK.B"), EM._us_secid("BRK_B")
    check("东财 secid：两种写法都含 106.BRK_B（同一只）",
          "106.BRK_B" in sb and "106.BRK_B" in su, f"{sb} vs {su}")
    check("东财 secid：BRK.B 不被切成 105.BRK（A 类股）",
          "105.BRK" not in sb and "106.BRK" not in sb, str(sb))

    # ==========================================================
    print("\nC. parse_quote 美股独立布局")
    # ==========================================================
    q = TX.parse_quote(FAKE_LINES["usAAPL"])
    check("解析成功", q is not None)
    check("code 归一为裸代码", q["code"] == "AAPL", str(q["code"]))
    check("raw_code 保留交易所写法", q["raw_code"] == "AAPL.OQ", str(q["raw_code"]))
    check("币种 USD", q["currency"] == "USD", str(q["currency"]))
    check("英文名", q["name_en"] == "Apple Inc.", str(q["name_en"]))
    check("PB 取 f51=45.67（不是 f58=34.61）", q["pb"] == 45.67, str(q["pb"]))
    check("股息率取 f52=0.30（不是 f47=8.98）", q["dividend_yield"] == 0.30,
          str(q["dividend_yield"]))
    check("52周高 f48", q["w52_high"] == 360.83, str(q["w52_high"]))
    check("52周低 f49", q["w52_low"] == 242.57, str(q["w52_low"]))
    check("美股无涨跌停（熔断不是价格限制）",
          q["limit_up"] is None and q["limit_down"] is None)

    # ==========================================================
    print("\nD. 单位口径（三市场，合成串按真实抓包值）")
    # ==========================================================
    check("美股成交量单位=股", q["volume_unit"] == "股", str(q["volume_unit"]))
    check("美股成交量不换算（31715296 股）", q["volume"] == 31715296, str(q["volume"]))
    check("美股成交额=万美元（11144489792/1e4）",
          abs(q["amount_wan"] - 1114448.9792) < 0.01, str(q["amount_wan"]))
    check("美股成交额单位=万美元", q["amount_unit"] == "万美元", str(q["amount_unit"]))
    # 关键回归点：f45 本来就是「亿」，再除 1e4 会把 5.12 万亿美元写成 5.12 亿美元
    check("美股市值不二次换算（51192.52 亿美元）",
          abs(q["mcap_yi"] - 51192.51753) < 0.01, str(q["mcap_yi"]))
    check("美股市值单位=亿美元", q["mcap_unit"] == "亿美元", str(q["mcap_unit"]))

    qh = TX.parse_quote(FAKE_LINES["hk00700"])
    check("港股币种 HKD（快照无该字段，按制度事实）", qh["currency"] == "HKD",
          str(qh["currency"]))
    check("港股成交量单位=股", qh["volume_unit"] == "股", str(qh["volume_unit"]))
    check("港股成交额=万港元（5211396745.59/1e4）",
          abs(qh["amount_wan"] - 521139.674559) < 0.01, str(qh["amount_wan"]))
    check("港股成交额单位=万港元", qh["amount_unit"] == "万港元", str(qh["amount_unit"]))
    check("港股市值=亿港元（31762.41，不是 3.18）",
          abs(qh["mcap_yi"] - 31762.4101) < 0.01, str(qh["mcap_yi"]))
    check("港股 PB 仍取 f58", qh["pb"] == 2.25, str(qh["pb"]))

    qa = TX.parse_quote(FAKE_LINES["sh600519"])
    check("A 股币种 CNY", qa["currency"] == "CNY", str(qa["currency"]))
    check("A 股成交量单位=手（不受港美股改动影响）", qa["volume_unit"] == "手",
          str(qa["volume_unit"]))
    check("A 股成交额仍是万元（442491 不换算）", qa["amount_wan"] == 442491,
          str(qa["amount_wan"]))
    check("A 股市值仍是亿元（19070.24）", qa["mcap_yi"] == 19070.24, str(qa["mcap_yi"]))
    check("A 股 PB 取 f46", qa["pb"] == 7.03, str(qa["pb"]))
    check("A 股不把涨停价当股息率", qa["dividend_yield"] is None)
    check("A 股不把跌停价当 52 周低", qa["w52_low"] is None)

    # ==========================================================
    print("\nE. K 线路由（美股走东财 / 原生周期不二次聚合）")
    # ==========================================================
    calls = []

    def fake_us_kline(code, days=250, fq="qfq", period="day"):
        calls.append({"code": code, "days": days, "fq": fq, "period": period})
        # 合成：日线 300 根 / 周线 200 根 / 月线 100 根，日期按周期真实间隔
        import datetime as dt
        n = {"day": 300, "week": 200, "month": 100}[period]
        step = {"day": 1, "week": 7, "month": 30}[period]
        end = dt.date(2026, 12, 9)
        rows = []
        for i in range(n):
            d = end - dt.timedelta(days=step * (n - 1 - i))
            rows.append({"date": d.isoformat(), "open": 300.0 + i, "close": 301.0 + i,
                         "high": 302.0 + i, "low": 299.0 + i, "volume": 1000000 + i})
        return {"rows": rows, "fq": fq, "source": "东方财富", "secid": "105." + code}

    orig_us = EM.fetch_us_kline_ex
    EM.fetch_us_kline_ex = fake_us_kline
    orig_tx_kline = TX.fetch_kline_ex
    tx_hit = []
    TX.fetch_kline_ex = lambda *a, **k: (tx_hit.append(a), {"rows": [], "fq": ""})[1]

    rows = S.fetch_kline("US", "AAPL", days=60, period="day")
    check("美股日线走东财（不走腾讯退化通道）", bool(calls) and not tx_hit,
          f"em_calls={len(calls)} tx_calls={len(tx_hit)}")
    check("日线截断到 60 根", len(rows) == 60, str(len(rows)))
    calls.clear()
    rw = S.fetch_kline("US", "AAPL", days=60, period="week")
    check("周线请求透传 period=week", calls and calls[-1]["period"] == "week",
          str(calls[-1] if calls else None))
    check("周线 60 根", len(rw) == 60, str(len(rw)))
    gaps = {(rw[i + 1]["date"], rw[i]["date"]) for i in range(len(rw) - 1)}
    import datetime as dt
    dd = [(dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days for a, b in
          [(rw[i]["date"], rw[i + 1]["date"]) for i in range(len(rw) - 1)]]
    check("周线间隔 7 天（原生周期未被当日线再聚合）", set(dd) == {7}, str(set(dd)))
    EM.fetch_us_kline_ex = orig_us
    TX.fetch_kline_ex = orig_tx_kline

    # ==========================================================
    print("\nF. 自选池全链路（加美股 → 合成 → 轮询口径）")
    # ==========================================================
    orig_http = TX.http.get
    TX.http.get = fake_http_get
    WQ.SS.any_trading = lambda keys: False
    if hasattr(WQ.cache, "clear"):
        WQ.cache.clear()
    # clean() 清掉了分组表，加自选前必须重新播种默认组（DAO 硬约束）
    DEF = D.ensure_default_watch_group()["id"]
    check("默认分组重新播种", bool(DEF))

    w_aapl = D.add_watchlist("AAPL", "US")
    w_brk = D.add_watchlist("BRK_B", "US")
    w_hk = D.add_watchlist("00700", "HK")
    w_a = D.add_watchlist("600519", "SH")
    check("美股可加自选（AAPL）", bool(w_aapl and w_aapl.get("id")))
    check("下划线类别股可加自选（BRK_B）", bool(w_brk and w_brk.get("id")))

    watches = D.list_watchlist()
    pack = WQ.get_watchlist_quotes([(w["market"], w["code"]) for w in watches])
    qs = pack["quotes"]
    check("行情包取到美股 AAPL", "US.AAPL" in qs, str(list(qs)))
    check("行情包取到类别股 BRK_B（symbol 桥接生效）", "US.BRK_B" in qs, str(list(qs)))
    check("港股与 A 股不受影响", "HK.00700" in qs and "SH.600519" in qs, str(list(qs)))

    built = WQ.build_items(watches, pack)
    items = {x["code"]: x for x in built["items"]}
    ua = items.get("AAPL") or {}
    check("美股 item 币种 USD", ua.get("currency") == "USD", str(ua.get("currency")))
    check("美股 item 成交量单位=股", ua.get("volume_unit") == "股", str(ua.get("volume_unit")))
    check("美股 item 成交额单位=万美元", ua.get("amount_unit") == "万美元",
          str(ua.get("amount_unit")))
    check("美股 item 市值单位=亿美元", ua.get("mcap_unit") == "亿美元",
          str(ua.get("mcap_unit")))
    check("美股 item 市值未被缩小 1 万倍",
          abs((ua.get("mcap_yi") or 0) - 51192.51753) < 0.01, str(ua.get("mcap_yi")))
    check("美股不在预测池 → 三字段 None（不编造）",
          ua.get("pred_direction") is None and ua.get("pred_confidence") is None
          and ua.get("pred_score") is None,
          f"{ua.get('pred_direction')}/{ua.get('pred_confidence')}/{ua.get('pred_score')}")
    ub = items.get("BRK_B") or {}
    check("BRK_B item 有行情（不是 pv_none_match）", ub.get("has_quote") is True,
          str(ub.get("has_quote")))
    check("BRK_B 现价 571.49（B 类股，不是 A 类股）", ub.get("price") == 571.49,
          str(ub.get("price")))
    uh = items.get("00700") or {}
    check("港股 item 成交额单位=万港元", uh.get("amount_unit") == "万港元",
          str(uh.get("amount_unit")))
    uaa = items.get("600519") or {}
    check("A 股 item 成交量单位=手", uaa.get("volume_unit") == "手",
          str(uaa.get("volume_unit")))

    slim = WQ.slim_quotes(pack, watches)
    sm = {x["code"]: x for x in slim["items"]}
    check("轮询带 currency（口径不跳变）", sm["AAPL"].get("currency") == "USD",
          str(sm["AAPL"].get("currency")))
    check("轮询带 volume_unit", sm["AAPL"].get("volume_unit") == "股")
    check("轮询带 amount_unit", sm["AAPL"].get("amount_unit") == "万美元")
    check("轮询带 mcap_unit", sm["AAPL"].get("mcap_unit") == "亿美元")
    check("轮询与全量口径一致",
          sm["AAPL"].get("amount_wan") == ua.get("amount_wan"),
          f"{sm['AAPL'].get('amount_wan')} vs {ua.get('amount_wan')}")

    # ==========================================================
    print("\nG. API（个股回落 / 自选写入 / 退市可查看）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()
    r = cli.post("/api/login", json={"username": os.environ["SF_ADMIN_USER"],
                                     "password": os.environ["SF_ADMIN_PASSWORD"]})
    csrf = (r.get_json() or {}).get("csrf_token", "")
    check("登录成功", r.status_code == 200 and bool(csrf), str(r.status_code))
    H = {"X-CSRF-Token": csrf}

    r = cli.get("/api/stock/US/AAPL")
    d = r.get_json() or {}
    check("美股个股 200（无预测记录也不 404）", r.status_code == 200, str(r.status_code))
    check("predicted=False", d.get("predicted") is False, str(d.get("predicted")))
    check("latest=None（不编造评分）", d.get("latest") is None)
    check("history=[]", d.get("history") == [])
    check("note 声明未纳入预测且不估算",
          "未纳入" in (d.get("note") or "") and "不估算" in (d.get("note") or ""),
          str(d.get("note")))
    check("回落带 master 主数据", (d.get("master") or {}).get("name") == "苹果",
          str(d.get("master")))
    check("回落带 quote 实时快照", (d.get("quote") or {}).get("price") == 352.27,
          str(d.get("quote")))

    r = cli.get("/api/stock/US/ZZZQ")
    check("退市美股仍可查看（status 不过滤）", r.status_code == 200, str(r.status_code))
    check("退市标的 master.status=delisted",
          ((r.get_json() or {}).get("master") or {}).get("status") == "delisted")

    r = cli.get("/api/stock/US/NOPE")
    check("库内无记录 404", r.status_code == 404, str(r.status_code))
    r = cli.get("/api/stock/US/AAPL'--")
    check("注入串 400", r.status_code == 400, str(r.status_code))

    r = cli.post("/api/watchlist", headers=H, json={"code": "BRK.B", "market": "US"})
    check("点号写法加自选不被拒（旧 isalnum 会 400）", r.status_code == 201,
          f"{r.status_code} {resp_text(r)[:80]}")
    r = cli.post("/api/watchlist", headers=H, json={"code": "AAPL'--", "market": "US"})
    check("注入串加自选 400", r.status_code == 400, str(r.status_code))

    r = cli.get("/api/watchlist")
    d = r.get_json() or {}
    us = [x for x in (d.get("items") or []) if x["market"] == "US"]
    check("自选列表含美股", len(us) >= 2, str(len(us)))
    check("列表美股全带 USD", all(x.get("currency") == "USD" for x in us),
          str([x.get("currency") for x in us]))

    r = cli.get("/api/pool/stocks?market=us&status=all")
    d = r.get_json() or {}
    check("股票池美股筛选 200", r.status_code == 200, str(r.status_code))
    check("池内美股全 USD",
          all(x.get("currency") == "USD" for x in (d.get("items") or [])),
          str([x.get("currency") for x in (d.get("items") or [])]))
    check("池内含下划线类别股",
          any(x["code"] == "BRK_B" for x in (d.get("items") or [])))

    TX.http.get = orig_http
    clean(D)

    print(f"\n{'=' * 60}")
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  - " + f)
        return 1
    print("美股底座造数验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())