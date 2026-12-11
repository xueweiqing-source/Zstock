#!/usr/bin/env python3
"""§6.3 美股底座真实 HTTP 联调（生产 web 进程 + 生产库 + 真实外部源）

与前端冒烟（build/test/render-smoke-watchlist.js 的美股场景）互补：
这里打真实端口，把 API 下发的美股行情/主数据/K 线，与**库内 SQL 真值**和
**东财 detail 原始字段**逐值对账，确认：

1. 主数据覆盖与筛选（market=us）口径与 stock_master 一致；
2. 个股页 predicted=False 回落真实存在，且**不编造评分**；
3. K 线周/月是东财**原生周期**（不是日线聚合），日期分布可证；
4. **单位口径**：美股成交量=股、成交额=万美元、市值=亿美元
   —— 用东财 f47/f48/f116（股/美元/美元）交叉验证，比值必须是 1 / 1e4 / 1e8；
5. `BRK_B`（库内下划线）与 `BRK.B`（腾讯点号）是同一只，两边都能取到；
6. 代码校验放开 `.` `_`，但注入/超长仍拒。

安全约束：
- **不动 admin 账号**：自建临时账号 __smoke_us__ 登录，finally 删除。
- **只读业务数据**：不写 stock_master / predictions / watchlist，不触发同步与流水线。
- 外部源只读，且请求量控制在个位数（东财 push2 是 IP 级限流源，密集请求会触发熔断）。

用法：
    docker compose exec -T web python deploy/test/smoke_us_market_http.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, "/app")

import requests  # noqa: E402

import db as D  # noqa: E402

BASE = os.environ.get("SF_SMOKE_BASE", "http://127.0.0.1:8501").rstrip("/")
S = requests.Session()
S.trust_env = False          # 本机代理会吞回环请求
PASS, FAIL, SKIP = [], [], []

SMOKE_USER = "__smoke_us__"
SMOKE_PW = "SmokeUs_2026_pwd"


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  OK " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def skip(name, why):
    SKIP.append(name)
    print(f"  SKIP {name}  [{why}]")


def call(method, path, body=None, csrf=None):
    h = {"X-CSRF-Token": csrf} if csrf else {}
    r = S.request(method, BASE + path, json=body, headers=h, timeout=90)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, {}


def drop_smoke_user():
    try:
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users WHERE username=%s", (SMOKE_USER,))
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] 临时账号清理失败，请手工删除 {SMOKE_USER}：{e}")


def db_truth():
    """库内真值，直接 SQL，不经被测 DAO。"""
    with D.get_conn() as conn:
        tot = D._rows(D._exec(conn, """
            SELECT COUNT(*) AS n,
                   SUM(status='active') AS act,
                   SUM(is_hot=1) AS hot,
                   SUM(is_st=1) AS st,
                   SUM(currency='USD') AS usd,
                   SUM(name_pinyin IS NOT NULL AND name_pinyin<>'') AS py
              FROM stock_master WHERE market='US'"""))[0]
        brk = D._rows(D._exec(conn, """
            SELECT code, name, currency FROM stock_master
             WHERE market='US' AND code LIKE %s ORDER BY code""", ("BRK%",)))
        aapl = D._rows(D._exec(conn, """
            SELECT code, name, currency, is_hot, hot_rank, status
              FROM stock_master WHERE market='US' AND code='AAPL'"""))
        # 美股绝不能有预测记录（§6.3 只做底座，未纳入流水线）
        preds = D._rows(D._exec(conn,
                                "SELECT COUNT(*) AS n FROM predictions WHERE market='US'"))[0]
    return tot, brk, (aapl[0] if aapl else None), int(preds["n"] or 0)


def main() -> int:
    D.init_db()
    D.upsert_user(SMOKE_USER, D._hash_password(SMOKE_PW),
                  note="§6.3 联调临时账号（脚本结束自动删除）", must_change=0)
    try:
        return run()
    finally:
        drop_smoke_user()


def run() -> int:
    sc, d = call("POST", "/api/login", {"username": SMOKE_USER, "password": SMOKE_PW})
    csrf = d.get("csrf_token")
    check("生产登录（临时账号）", sc == 200 and bool(csrf), str(sc))
    if not csrf:
        return report()

    tot, brk, aapl, n_pred = db_truth()
    print(f"\n  [库内] 美股 {tot['n']} 只（在市 {tot['act']}、热点 {tot['hot']}、"
          f"USD {tot['usd']}、拼音 {tot['py']}），predictions 美股记录 {n_pred} 条")

    # ---- A 主数据规模与口径 ----
    print("\n[A] 主数据覆盖与筛选")
    check("美股已落库（§6.3 全量）", int(tot["n"] or 0) > 10000, str(tot["n"]))
    check("美股全部 USD 计价", int(tot["usd"] or 0) == int(tot["n"] or 0),
          f"usd={tot['usd']} total={tot['n']}")
    check("美股 ST 恒 0（ST 是 A 股独有制度）", int(tot["st"] or 0) == 0, str(tot["st"]))
    check("美股未纳入预测流水线（predictions 无 US）", n_pred == 0, str(n_pred))

    sc, d = call("GET", "/api/pool/stocks?market=us&page_size=5")
    check("GET 股票池 market=us 200", sc == 200, str(sc))
    items = d.get("items") or []
    check("返回美股标的", bool(items) and all(x["market"] == "US" for x in items),
          str([x.get("market") for x in items]))
    check("列表带 currency 字段", bool(items) and all("currency" in x for x in items))
    check("列表币种全 USD", bool(items) and all(x.get("currency") == "USD" for x in items),
          str([x.get("currency") for x in items]))
    api_total = int(d.get("total") or 0)
    check("默认只算在市（与库内 active 一致）", api_total == int(tot["act"] or 0),
          f"api={api_total} db_active={tot['act']}")

    sc, d = call("GET", "/api/pool/stocks?market=us&status=all&page_size=5")
    check("含退市时总数=库内全量", int(d.get("total") or 0) == int(tot["n"] or 0),
          f"api={d.get('total')} db={tot['n']}")

    sc, d = call("GET", "/api/pool/stats")
    us_stat = next((m for m in (d.get("markets") or []) if m["market"] == "US"), None)
    check("覆盖统计含 US 行", us_stat is not None)
    if us_stat:
        check("统计总数与库内一致", int(us_stat["total"]) == int(tot["n"] or 0),
              f"api={us_stat['total']} db={tot['n']}")
        check("统计 ST=0", int(us_stat.get("st") or 0) == 0, str(us_stat.get("st")))

    # ---- B 代码校验：放开 . _ 但仍拒注入 ----
    print("\n[B] 代码校验口径")
    sc, d = call("GET", "/api/stock/US/AAPL")
    check("AAPL 详情 200", sc == 200, str(sc))
    sc, _ = call("GET", "/api/stock/US/BRK_B")
    check("下划线代码 BRK_B 不被拒（非 400）", sc != 400, str(sc))
    sc, _ = call("GET", "/api/stock/US/BRK.B")
    check("点号代码 BRK.B 不被拒（非 400）", sc != 400, str(sc))
    sc, d = call("GET", "/api/stock/US/AAPL'--")
    check("注入串 400", sc == 400, str(sc))
    sc, d = call("GET", "/api/stock/US/" + "A" * 20)
    check("超长代码 400", sc == 400, str(sc))
    sc, d = call("GET", "/api/stock/XX/AAPL")
    check("非法市场 400", sc == 400, str(sc))
    # 必须选**格式合法**（≤12 位、纯字母）但库内没有的代码，
    # 否则会被代码校验拦成 400，测不到 404 分支（ZZZZZZNOTEXIST 长 14 位就是反例）
    sc, d = call("GET", "/api/stock/US/ZZZZQ")
    check("格式合法但库内无记录 404", sc == 404, str(sc))
    check("404 错误码语义正确", d.get("error") == "not_found", str(d.get("error")))

    # ---- C 个股页未预测态：如实标缺口，不编造 ----
    print("\n[C] 个股页 predicted=False 回落")
    sc, d = call("GET", "/api/stock/US/AAPL")
    check("predicted 明确为 False", d.get("predicted") is False, str(d.get("predicted")))
    check("latest 为 None（不编造评分）", d.get("latest") is None, str(d.get("latest")))
    check("history 为空列表", d.get("history") == [], str(d.get("history")))
    check("note 如实说明未纳入预测", "未纳入" in (d.get("note") or ""), str(d.get("note")))
    check("note 声明不估算", "不估算" in (d.get("note") or ""), str(d.get("note")))
    m = d.get("master") or {}
    check("回落带 master", bool(m))
    if aapl:
        check("master 名称与库内一致", m.get("name") == aapl["name"],
              f"api={m.get('name')} db={aapl['name']}")
        check("master 币种与库内一致", m.get("currency") == aapl["currency"])
        check("master 热点名次与库内一致", m.get("hot_rank") == aapl["hot_rank"],
              f"api={m.get('hot_rank')} db={aapl['hot_rank']}")
    q = d.get("quote") or {}
    if not q:
        skip("实时快照对账", "腾讯美股快照本轮不可用（源限流/熔断），不拿估算值顶替")
    else:
        check("快照 code 归一为裸代码", q.get("code") == "AAPL", str(q.get("code")))
        check("快照保留 raw_code 交易所写法", (q.get("raw_code") or "").startswith("AAPL"),
              str(q.get("raw_code")))
        check("快照币种 USD", q.get("currency") == "USD", str(q.get("currency")))
        check("美股无涨跌停（熔断不是价格限制）",
              q.get("limit_up") is None and q.get("limit_down") is None,
              f"{q.get('limit_up')}/{q.get('limit_down')}")
        check("PB 有值且为正", (q.get("pb") or 0) > 0, str(q.get("pb")))
        check("成交量单位=股", q.get("volume_unit") == "股", str(q.get("volume_unit")))
        check("成交额单位=万美元", q.get("amount_unit") == "万美元", str(q.get("amount_unit")))
        check("市值单位=亿美元", q.get("mcap_unit") == "亿美元", str(q.get("mcap_unit")))
        verify_units(q)

    # ---- D 单位口径与东财原始字段交叉验证 ----
    # （verify_units 在 C 段内调用，见下方函数）

    # ---- E K 线：原生周期可证 ----
    print("\n[E] K 线周期与来源")
    sc, d = call("GET", "/api/stock/US/AAPL/klines?days=60&period=day")
    check("日线 200", sc == 200, str(sc))
    day_rows = d.get("rows") or []
    check("日线根数 > 30（不是腾讯退化的 2 根）", len(day_rows) > 30, str(len(day_rows)))
    check("日线来源标注 eastmoney", d.get("source") == "eastmoney", str(d.get("source")))
    check("日线 period_mode=daily", d.get("period_mode") == "daily", str(d.get("period_mode")))
    check("美股复权口径为前复权", d.get("fq") == "qfq", str(d.get("fq")))

    sc, dw = call("GET", "/api/stock/US/AAPL/klines?days=60&period=week")
    wk = dw.get("rows") or []
    check("周线 200 且有数据", sc == 200 and len(wk) > 20, f"{sc} n={len(wk)}")
    check("周线 period_mode=native（原生非聚合）", dw.get("period_mode") == "native",
          str(dw.get("period_mode")))
    sc, dm = call("GET", "/api/stock/US/AAPL/klines?days=60&period=month")
    mo = dm.get("rows") or []
    check("月线 200 且有数据", sc == 200 and len(mo) > 20, f"{sc} n={len(mo)}")
    check("月线 period_mode=native", dm.get("period_mode") == "native",
          str(dm.get("period_mode")))

    if day_rows and wk and mo:
        check("三周期根数递减（日>周>月，同 days 口径）",
              len(day_rows) >= len(wk) >= len(mo),
              f"{len(day_rows)}/{len(wk)}/{len(mo)}")
        # 同 days=60 时三周期都取满 60 根、末根都是最新交易日 —— 这是**正确行为**。
        # 证明周期真实不同要看**起始日期**：60 根日线约 3 个月，60 根月线约 5 年。
        d_span = _daydiff(day_rows[0]["date"], day_rows[-1]["date"])
        m_span = _daydiff(mo[0]["date"], mo[-1]["date"])
        check("同根数下月线跨度远大于日线（周期真实不同，非换标签）",
              m_span > d_span * 5,
              f"day {day_rows[0]['date']}→{day_rows[-1]['date']} ({d_span}天) vs "
              f"month {mo[0]['date']}→{mo[-1]['date']} ({m_span}天)")
        w_span = _daydiff(wk[0]["date"], wk[-1]["date"])
        check("周线跨度介于日线与月线之间", d_span < w_span < m_span,
              f"{d_span}/{w_span}/{m_span} 天")
        # 月线相邻两根间隔应 ≥27 天；日线聚合出来的"月"也满足，
        # 但原生月线能覆盖更长历史 —— 用总跨度证明原生（聚合受 500 根日线上限）
        span_mo = (mo[-1]["date"], mo[0]["date"])
        check("月线跨度 > 3 年（原生生历史，聚合最多约 2 年）",
              int(span_mo[0][:4]) - int(span_mo[1][:4]) >= 3,
              f"{span_mo[1]} → {span_mo[0]}")
        gaps = [_daydiff(wk[i]["date"], wk[i + 1]["date"]) for i in range(len(wk) - 1)]
        check("周线相邻间隔约 7 天", gaps and all(5 <= g <= 9 for g in gaps),
              str(sorted(set(gaps))))
    else:
        skip("周期分布校验", "K 线本轮取数不全（东财限流/熔断）")

    sc, d = call("GET", "/api/stock/US/AAPL/klines?days=60&period=year")
    check("非法周期 400", sc == 400, str(sc))

    # ---- F BRK_B / BRK.B 同一只 ----
    print("\n[F] 类别股两套写法等价")
    sc1, d1 = call("GET", "/api/stock/US/BRK_B/klines?days=30")
    sc2, d2 = call("GET", "/api/stock/US/BRK.B/klines?days=30")
    r1, r2 = d1.get("rows") or [], d2.get("rows") or []
    if r1 and r2:
        check("BRK_B 与 BRK.B K 线末根一致", r1[-1] == r2[-1],
              f"{r1[-1]} vs {r2[-1]}")
        check("BRK_B 与 BRK.B 根数一致", len(r1) == len(r2), f"{len(r1)}/{len(r2)}")
        check("BRK_B 不是 BRK_A（价格量级差千倍）",
              (r1[-1]["close"] or 0) < 5000, str(r1[-1]["close"]))
    else:
        skip("类别股等价校验", f"K 线取数不全 sc={sc1}/{sc2} n={len(r1)}/{len(r2)}")
    check("库内类别股落下划线口径", any(x["code"] == "BRK_B" for x in brk),
          str([x["code"] for x in brk]))

    # ---- G 自选池：美股可加、行情取到、口径元数据齐全 ----
    print("\n[G] 自选池美股链路（只读，不写自选）")
    sc, d = call("GET", "/api/watchlist")
    check("自选池 200", sc == 200, str(sc))
    us_items = [x for x in (d.get("items") or []) if x.get("market") == "US"]
    if us_items:
        it = us_items[0]
        check("美股自选带 currency", it.get("currency") == "USD", str(it.get("currency")))
        check("美股自选预测字段为 None（不在池）",
              it.get("pred_direction") is None and it.get("pred_score") is None,
              f"{it.get('pred_direction')}/{it.get('pred_score')}")
        if it.get("has_quote"):
            check("美股自选成交量单位=股", it.get("volume_unit") == "股",
                  str(it.get("volume_unit")))
            check("美股自选市值单位=亿美元", it.get("mcap_unit") == "亿美元",
                  str(it.get("mcap_unit")))
        else:
            skip("美股自选行情口径", "该标的本轮无行情（源限流）")
    else:
        skip("美股自选校验", "生产自选池当前没有美股标的（不新增写入）")

    # 轻量轮询必须同样带口径元数据，否则首屏标 $、轮询后变裸数字
    sc, d = call("GET", "/api/watchlist/quotes")
    check("轮询接口 200", sc == 200, str(sc))
    qitems = d.get("items") or []
    if qitems:
        check("轮询项带 currency", all("currency" in x for x in qitems))
        check("轮询项带单位元数据",
              all(("volume_unit" in x and "mcap_unit" in x) for x in qitems))
    else:
        skip("轮询口径校验", "自选池为空")

    return report()


def _daydiff(a: str, b: str) -> int:
    from datetime import date
    da = date(*map(int, a.split("-")))
    db_ = date(*map(int, b.split("-")))
    return (db_ - da).days


def verify_units(q: dict) -> None:
    """用东财 detail 原始字段交叉验证美股单位口径。

    东财 f47=成交量(股)、f48=成交额(美元)、f116=总市值(美元)。
    腾讯换算后：volume 应=f47、amount_wan 应=f48/1e4、mcap_yi 应=f116/1e8。
    比值偏离即口径错（此前港股一直按 A 股单位展示，成交额虚报 1 万倍）。
    """
    print("\n[D] 单位口径与东财原始字段交叉验证")
    from services.providers import eastmoney as EM
    d = EM._detail_get("105.AAPL", "f47,f48,f116,f167")
    if not d or not d.get("f48"):
        skip("单位交叉验证", "东财 detail 本轮不可用（IP 级限流/熔断），不做估算比对")
        return
    em_vol, em_amt, em_mc = d.get("f47"), d.get("f48"), d.get("f116")
    tx_vol, tx_amt, tx_mc = q.get("volume"), q.get("amount_wan"), q.get("mcap_yi")
    print(f"    东财原始: vol={em_vol} 股  amt={em_amt} USD  mcap={em_mc} USD")
    print(f"    API 下发: vol={tx_vol} 股  amt={tx_amt} 万美元  mcap={tx_mc} 亿美元")

    def close(a, b, tol=0.02):
        if not a or not b:
            return False
        return abs(a - b) / max(abs(b), 1e-9) <= tol

    # 成交量：两源快照时点可能差几分钟，放宽到 10%
    check("成交量=股（与东财 f47 同量级）", close(tx_vol, em_vol, 0.10),
          f"tx={tx_vol} em={em_vol}")
    check("成交额=万美元（东财 f48/1e4）", close(tx_amt, em_amt / 1e4, 0.10),
          f"tx={tx_amt} em/1e4={em_amt / 1e4:.2f}")
    # 腾讯 f[45] 本身就是「亿」，不做换算；东财 f116 是「元」，/1e8 才可比
    check("总市值=亿美元（东财 f116/1e8）", close(tx_mc, em_mc / 1e8, 0.02),
          f"tx={tx_mc} em/1e8={em_mc / 1e8:.2f}")
    check("市值未被缩小 1 万倍（f45 本就是亿，不该再除）",
          tx_mc is not None and em_mc and tx_mc > em_mc / 1e12,
          f"tx={tx_mc} em/1e12={em_mc / 1e12:.4f}")
    check("PB 与东财 f167 一致（美股真位 f51）", close(q.get("pb"), d.get("f167"), 0.02),
          f"tx={q.get('pb')} em={d.get('f167')}")
    # 反面断言：若仍按 A 股口径（不换算），成交额会是这里的 1e4 倍
    check("成交额未被虚报 1 万倍", tx_amt is not None and em_amt and tx_amt < em_amt,
          f"tx={tx_amt} em={em_amt}")


def report() -> int:
    print(f"\n{'=' * 60}")
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)} / 跳过 {len(SKIP)}")
    if SKIP:
        print("跳过项（源不可用，如实标注不估算）：")
        for s in SKIP:
            print("  - " + s)
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  - " + f)
        return 1
    print("美股底座真实 HTTP 联调全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())