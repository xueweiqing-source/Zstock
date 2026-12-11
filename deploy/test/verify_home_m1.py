#!/usr/bin/env python3
"""M1 首页（指数栏 / 消息栏 / 预测栏）验收脚本

覆盖：
A. 指数栏 `GET /api/market/indices`：字段完整性（status/open/prev_close/quote_time_*/is_stale）、
   区域过滤、refresh_interval 与交易时段联动、匿名 401
B. 消息栏纯逻辑：时间归一化（东财/ RFC822）、标题归一化 hash、同事件多源去重、TOP10 排序
C. 消息栏落库：upsert 幂等（同 title_hash 只留最早来源）+ 榜单 24h 活跃窗口 + 7 天清理
D. 消息栏接口：`GET /api/news`（cn/intl 分栏、is_stale、next_fetch_at、时间格式）、`POST /api/news/refresh`
   的 CSRF 校验与 1 次/分钟限流
E. 预测栏 `GET /api/predictions`：默认取最新一期、市场/方向/置信度/仅看缺口筛选、
   白名单排序、服务端分页、summary 全期口径
F. K 线周期聚合（services/klines.py）：周/月 OHLC 与成交量口径
G. 旧接口不回归：/api/dashboard、/api/runs、/api/indices

用法：
    DB_HOST=127.0.0.1 DB_PORT=13307 DB_USER=zstock DB_PASSWORD=xxx DB_NAME=zstock \
    SF_ADMIN_PASSWORD=x python deploy/test/verify_home_m1.py
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")   # 别让验证脚本起常驻线程
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


def main() -> int:
    import db as D
    from services import klines as K
    from services import news as N
    D.init_db()

    # ==========================================================
    print("\nA. 指数栏接口")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    # 库内 users 表是唯一权威（见 CHANGELOG「M4 坑」）：长期环境里管理员口令
    # 常在页面内改过，env 的 SF_ADMIN_PASSWORD 早已不匹配库内哈希。
    # 所以这里不赌 env —— 先用 env 试一次，失败就自建临时账号，收尾删除。
    # 绝不重置真实管理员口令。
    TEMP_USER, TEMP_PW = "__verify_homem1__", "Hm1#verify2026"
    CRED = {"user": os.environ.get("SF_ADMIN_USER", "admin"),
            "pw": os.environ.get("SF_ADMIN_PASSWORD", ""), "temp": None}

    def _login(c):
        r = c.post("/api/login", json={"username": CRED["user"], "password": CRED["pw"]})
        if r.status_code == 200:
            return r
        if CRED["temp"] is None:
            # 注意：ensure_admin_user 在库内已有账号时返回 "exists" 且**不动库**，
            # 所以这里必须直接 upsert —— 否则临时账号根本没建，登录继续 401。
            with D.get_conn() as conn:
                D._exec(conn, "DELETE FROM users WHERE username=%s", (TEMP_USER,))
            D.upsert_user(TEMP_USER, D._hash_password(TEMP_PW), note="verify_home_m1 临时账号")
            CRED.update(user=TEMP_USER, pw=TEMP_PW, temp=TEMP_USER)
            print(f"  [提示] env 口令登录失败，已改用临时账号 {TEMP_USER}")
        return c.post("/api/login", json={"username": CRED["user"], "password": CRED["pw"]})

    r = cli.get("/api/market/indices")
    check("匿名访问 401", r.status_code == 401, str(r.status_code))

    r = _login(cli)
    check("登录成功", r.status_code == 200, r.get_data(as_text=True)[:120])
    csrf = (r.get_json() or {}).get("csrf_token", "")

    r = cli.get("/api/market/indices")
    body = r.get_json() or {}
    check("指数栏 200", r.status_code == 200, str(r.status_code))
    check("返回 items/groups 结构", isinstance(body.get("items"), list) and isinstance(body.get("groups"), list))
    check("含 refresh_interval 字段", "refresh_interval" in body)
    check("含 calendar_verified 标记", "calendar_verified" in body)

    items = body.get("items") or []
    if items:
        need = {"name", "code", "market", "status", "status_label", "is_trading",
                "price", "open", "prev_close", "change", "change_pct",
                "quote_time_local", "quote_time_bj", "quote_time_source", "source"}
        missing = sorted(need - set(items[0].keys()))
        check("卡片字段齐全（PRD §5.1.2）", not missing, f"缺 {missing}")
        check("status 取值合法", all(i["status"] in ("TRADING", "CLOSED", "HOLIDAY", "UNKNOWN") for i in items))
        check("涨跌额与涨跌幅同号（有值时）",
              all((i["change"] is None or i["change_pct"] is None
                   or (i["change"] >= 0) == (i["change_pct"] >= 0)) for i in items))
        check("交易中 → refresh_interval=10", (body["refresh_interval"] == 10) == bool(body.get("any_trading")),
              f"any_trading={body.get('any_trading')} interval={body['refresh_interval']}")
    else:
        print("  ! 指数为空（外网不可达时不判失败）")

    r = cli.get("/api/market/indices?regions=hk")
    b2 = r.get_json() or {}
    check("区域过滤生效（仅 hk）",
          r.status_code == 200 and all(i["region"] == "hk" for i in b2.get("items") or [])
          and b2.get("regions") == ["hk"], str(b2.get("regions")))

    r = cli.get("/api/market/indices?regions=a,hk")
    check("区域别名 a 归一为 a_shares", (r.get_json() or {}).get("regions") == ["a_shares", "hk"],
          str((r.get_json() or {}).get("regions")))

    # ==========================================================
    print("\nB. 消息栏归一化 / 去重 / 排序")
    # ==========================================================
    dt_cn = N.parse_time("2026-12-08 14:30:00")
    check("东财时间解析（北京时间原样）",
          dt_cn is not None and dt_cn.strftime("%Y-%m-%d %H:%M") == "2026-12-08 14:30")
    dt_fg = N.parse_time("Mon, 07 Dec 2026 20:42:19 GMT")
    check("RSS 时间解析（UTC→北京时间 +8）",
          dt_fg is not None and dt_fg.strftime("%Y-%m-%d %H:%M") == "2026-12-08 04:42",
          str(dt_fg))
    check("无法解析的时间返回 None（不臆造）", N.parse_time("上次收盘") is None)

    check("标题归一化去掉标点/空白/大小写",
          N.norm_title("Fed's Rate！ 决议 ") == N.norm_title("feds rate决议"))
    check("同事件不同标点 → 同一 title_hash",
          N.title_hash("Fed's Rate Decision!") == N.title_hash("Feds rate decision"))

    raw = [
        {"title": "某事件 A", "time": "2026-12-08 10:00:00", "source": "东方财富7x24快讯", "url": "u1"},
        {"title": "某事件 A！", "time": "2026-12-08 10:05:00", "source": "CNBC", "url": "u2"},
        {"title": "某事件 B", "time": "2026-12-08 09:00:00", "source": "CNBC", "url": "u3"},
    ]
    norm = [N._normalize(x, "domestic") for x in raw]
    deduped = N._dedupe([x for x in norm if x])
    check("同事件多源去重（3 → 2）", len(deduped) == 2, str(len(deduped)))
    kept = [x for x in deduped if x["title"].startswith("某事件 A")]
    check("保留来源权重更高者（东财 5 > CNBC 3）",
          kept and kept[0]["source"] == "东方财富7x24快讯", str(kept[0]["source"]) if kept else "none")

    many = [{"title": f"标题{i}", "time": f"2026-12-08 {10 + i // 6:02d}:{i % 6 * 10:02d}:00",
             "source": "CNBC", "url": f"u{i}"} for i in range(15)]
    top = N._top([x for x in (N._normalize(y, "foreign") for y in many) if x], 10)
    check("TOP10 截断", len(top) == 10, str(len(top)))
    times = [t["news_time"] for t in top]
    check("TOP10 按发布时间倒序", times == sorted(times, reverse=True), str(times[:3]))
    check("最新一条在最前（12:20）", top[0]["news_time"].endswith("12:20:00"), top[0]["news_time"])

    # ==========================================================
    print("\nC. 消息栏落库（幂等 / 活跃窗口 / 清理）")
    # ==========================================================
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM news_items WHERE LEFT(run_id,4)='bar_'")

    base = {
        "region": "foreign", "rank": 1, "fetched_at": "2026-12-08 10:00:00",
        "hash": "h1", "title_hash": "t1", "news_time": "2026-12-08 09:00:00",
        "url": "http://a", "summary": "", "source": "CNBC", "run_id": "bar_20261208_1000",
    }
    D.upsert_bar_news([dict(base, title="事件一")])
    # 同一 title_hash 再写一次：来源/标题/链接不能被覆盖，只更新名次与心跳
    D.upsert_bar_news([dict(base, title="事件一(转载)", source="Investing.com",
                           url="http://b", rank=3, fetched_at="2026-12-08 10:05:00",
                           run_id="bar_20261208_1005")])
    # **幂等要查库，不能查榜单**：list_bar_news 带 24h 活跃窗口，
    # 而本段造数写死 2026-12-08，跑脚本的日期一过窗口就返回 0 行，
    # 会把「幂等正确」误报成失败（夹具日期老化，不是产品缺陷）。
    with D.get_conn() as conn:
        rows = D._rows(D._exec(conn, """
            SELECT title_hash, source, title, `rank`, url FROM news_items
             WHERE title_hash='t1'"""))   # rank 是 MySQL 8 保留字，必须反引号
    check("upsert 幂等（同 title_hash 只有 1 行）", len(rows) == 1, str(len(rows)))
    if rows:
        check("保留最早来源（不被后到的低权重源覆盖）", rows[0]["source"] == "CNBC", str(rows[0]["source"]))
        check("标题未被覆盖", rows[0]["title"] == "事件一", rows[0]["title"])
        check("链接未被覆盖", rows[0]["url"] == "http://a", str(rows[0]["url"]))
        check("名次已刷新为最新批次", rows[0]["rank"] == 3, str(rows[0]["rank"]))

    # 活跃窗口：心跳 25h 前的条目不应出现在榜单
    old = dict(base, title="陈年事件", title_hash="t2", hash="h2", url="http://c",
               run_id="bar_20261207_0900")
    D.upsert_bar_news([old])
    with D.get_conn() as conn:
        D._exec(conn, """UPDATE news_items SET fetched_at = NOW() - INTERVAL 25 HOUR
                         WHERE title_hash='t2'""")
    titles = [r["title"] for r in D.list_bar_news("foreign", limit=10)]
    check("24h 活跃窗口生效（旧心跳不入榜）", "陈年事件" not in titles, str(titles))

    with D.get_conn() as conn:
        D._exec(conn, """UPDATE news_items SET fetched_at = NOW() - INTERVAL 8 DAY
                         WHERE title_hash='t2'""")
    removed = D.cleanup_bar_news(7)
    check("7 天清理生效", removed >= 1, f"删除 {removed} 条")

    meta = D.bar_news_meta()
    check("bar_news_meta 返回最后拉取时点", "last_fetch" in meta and "count" in meta, str(meta))

    # ==========================================================
    print("\nD. 消息栏接口（分栏 / CSRF / 限流）")
    # ==========================================================
    for region in ("cn", "intl"):
        r = cli.get(f"/api/news?region={region}&limit=10")
        b = r.get_json() or {}
        check(f"GET /api/news?region={region} 200", r.status_code == 200, str(r.status_code))
        check(f"{region} 返回 items/is_stale/next_fetch_at",
              all(k in b for k in ("items", "is_stale", "fetched_at", "next_fetch_at")))
        check(f"{region} 条数 ≤ limit",
              len(b.get("items") or []) <= 10)
        # 时间必须是 `%Y-%m-%d %H:%M:%S`。DB 的 DATETIME 取出来是 datetime 对象，
        # 若没人管会被 Flask 编码成 RFC 1123（'Tue, 08 Dec 2026 15:49:16 GMT'）——
        # 北京时间挂 GMT 后缀，前端排序/展示全错。见 app/json_provider.py。
        ts_re = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        items = b.get("items") or []
        bad = [i.get("fetched_at") for i in items
               if i.get("fetched_at") and not ts_re.match(str(i.get("fetched_at")))]
        check(f"{region} 条目 fetched_at 为 %Y-%m-%d %H:%M:%S",
              not bad, f"非法值 {bad[:2]}")
        bad_pub = [i.get("published_at") for i in items
                   if i.get("published_at") and not ts_re.match(str(i.get("published_at")))]
        check(f"{region} 条目 published_at 为 %Y-%m-%d %H:%M:%S",
              not bad_pub, f"非法值 {bad_pub[:2]}")
        check(f"{region} 顶层 fetched_at 同为字符串时间格式",
              not b.get("fetched_at") or bool(ts_re.match(str(b.get("fetched_at")))),
              str(b.get("fetched_at")))

    r = cli.get("/api/news?region=bad")
    check("非法 region → 400", r.status_code == 400, str(r.status_code))

    r = cli.post("/api/news/refresh", json={})
    check("手动刷新缺 CSRF → 403", r.status_code == 403, str(r.status_code))

    cli2 = app.test_client()
    r = _login(cli2)
    csrf2 = (r.get_json() or {}).get("csrf_token", "")
    r1 = cli2.post("/api/news/refresh", json={}, headers={"X-CSRF-Token": csrf2})
    r2 = cli2.post("/api/news/refresh", json={}, headers={"X-CSRF-Token": csrf2})
    check("带 CSRF 可触发刷新（200/500 均有响应体）",
          r1.status_code in (200, 500), str(r1.status_code))
    check("1 次/分钟限流生效（第二次 429）", r2.status_code == 429, str(r2.status_code))

    # ==========================================================
    print("\nE. 预测栏分页 / 筛选 / 排序")
    # ==========================================================
    run_id = "20991231_235900"
    with D.get_conn() as conn:
        D._exec(conn, "DELETE FROM predictions WHERE run_id=%s", (run_id,))
        D._exec(conn, "DELETE FROM quotes_snap WHERE run_id=%s", (run_id,))
        D._exec(conn, "DELETE FROM runs WHERE run_id=%s", (run_id,))
        D._exec(conn, """INSERT INTO runs (run_id, generated_at, market_trend, market_score,
                           news_count, stock_count, is_trading_day)
                         VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (run_id, "2099-12-31 23:59:00", "偏多", 66.5, 12, 6, 1))
        spec = [
            ("000001", "SH", "平安银行", "看涨", "高", 78.0, 0),
            ("600519", "SZ", "示例A", "看涨", "中", 70.0, 2),
            ("00700", "HK", "腾讯控股", "震荡", "中", 55.0, 0),
            ("000002", "SZ", "示例B", "看跌", "低", 40.0, 1),
            ("300750", "SZ", "示例C", "看涨", "高", 82.0, 0),
            ("920002", "BJ", "北交示例", "震荡", "低", 50.0, 0),
        ]
        for code, mkt, name, d, conf, score, gaps in spec:
            D._exec(conn, """INSERT INTO predictions
                (run_id, code, market, name, direction, confidence, composite_score, brief,
                 price_at_pred, created_at, target_date, confidence_score, run_type,
                 gap_count, gaps_json)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (run_id, code, mkt, name, d, conf, score, f"{d}·{conf}",
                     10.0, "2099-12-31 23:59:00", "2100-01-04", 80.0, "manual",
                     gaps, json.dumps([f"基本面-项{i}" for i in range(gaps)], ensure_ascii=False)))
            D._exec(conn, """INSERT INTO quotes_snap
                (run_id, code, market, price, change_pct, pe_ttm, pb)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (run_id, code, mkt, 10.0 + gaps, (-1) ** gaps * (0.5 + gaps), 12.0 + gaps, 1.5))

    r = cli.get(f"/api/predictions?run_id={run_id}")
    b = r.get_json() or {}
    check("预测栏 200", r.status_code == 200, str(r.status_code))
    check("默认分页 20 条/页", b.get("page_size") == 20, str(b.get("page_size")))
    check("返回 total/pages/summary/run",
          all(k in b for k in ("total", "pages", "summary", "run")))
    check("默认按综合分降序", [i["composite_score"] for i in b["items"]] == sorted(
        [i["composite_score"] for i in b["items"]], reverse=True))
    check("联表带出现价/涨跌幅/PE/PB",
          all(k in b["items"][0] for k in ("price", "change_pct", "pe_ttm", "pb")))
    check("summary 全期口径（样本 6）", b["summary"]["n"] == 6, str(b["summary"]["n"]))
    check("summary 缺口条目总数 = 3", b["summary"].get("gap_items") == 3, str(b["summary"].get("gap_items")))
    check("summary 缺口标的数 = 2", b["summary"].get("gap_stocks") == 2, str(b["summary"].get("gap_stocks")))

    b = (cli.get(f"/api/predictions?run_id={run_id}&market=a").get_json() or {})
    check("市场筛选 A股含北交所（5 只）", b.get("total") == 5, str(b.get("total")))
    b = (cli.get(f"/api/predictions?run_id={run_id}&market=hk").get_json() or {})
    check("市场筛选 港股（1 只）", b.get("total") == 1, str(b.get("total")))
    b = (cli.get(f"/api/predictions?run_id={run_id}&direction=看涨").get_json() or {})
    check("方向筛选 看涨（3 只）", b.get("total") == 3, str(b.get("total")))
    b = (cli.get(f"/api/predictions?run_id={run_id}&confidence=高").get_json() or {})
    check("置信度筛选 高（2 只）", b.get("total") == 2, str(b.get("total")))
    b = (cli.get(f"/api/predictions?run_id={run_id}&only_gap=1").get_json() or {})
    check("仅看有缺口（2 只）", b.get("total") == 2, str(b.get("total")))
    check("有缺口的明细已回填 gaps 数组",
          all(isinstance(i.get("gaps"), list) and i["gaps"] for i in b.get("items") or []))

    b = (cli.get(f"/api/predictions?run_id={run_id}&sort=change_pct&order=asc").get_json() or {})
    pcts = [i["change_pct"] for i in b.get("items") or [] if i["change_pct"] is not None]
    check("按涨跌幅升序排序", pcts == sorted(pcts), str(pcts))

    b = (cli.get(f"/api/predictions?run_id={run_id}&sort=; DROP TABLE predictions;--").get_json() or {})
    check("非法 sort 回落白名单（不拼接 SQL）", r.status_code == 200 and b.get("total") == 6)

    b = (cli.get(f"/api/predictions?run_id={run_id}&page=2&page_size=4").get_json() or {})
    check("服务端分页：第 2 页 2 条", len(b.get("items") or []) == 2, str(len(b.get("items") or [])))
    check("分页 pages = 2", b.get("pages") == 2, str(b.get("pages")))

    r = cli.get("/api/predictions?run_id=not-exist")
    check("不存在的期号 404", r.status_code == 404, str(r.status_code))

    # ==========================================================
    print("\nF. K 线周期聚合口径")
    # ==========================================================
    daily = [
        {"date": "2026-12-01", "open": 10, "close": 11, "high": 12, "low": 9.5, "volume": 100},
        {"date": "2026-12-02", "open": 11, "close": 12, "high": 13, "low": 10.5, "volume": 200},
        {"date": "2026-12-03", "open": 12, "close": 11.5, "high": 12.5, "low": 11, "volume": 300},
        {"date": "2026-12-04", "open": 11.5, "close": 13, "high": 14, "low": 11, "volume": 400},
    ]
    wk = K.aggregate(daily, "week")
    check("周线聚合成 1 根", len(wk) == 1, str(len(wk)))
    if wk:
        w = wk[0]
        check("周线 开=首日开 10", w["open"] == 10, str(w["open"]))
        check("周线 收=末日收 13", w["close"] == 13, str(w["close"]))
        check("周线 高=区间最高 14", w["high"] == 14, str(w["high"]))
        check("周线 低=区间最低 9.5", w["low"] == 9.5, str(w["low"]))
        check("周线 量=累加 1000", w["volume"] == 1000, str(w["volume"]))
        check("周线日期标区间最后交易日", w["date"] == "2026-12-04", w["date"])

    mo = K.aggregate(daily + [{"date": "2027-01-04", "open": 13, "close": 12,
                               "high": 13.5, "low": 11.5, "volume": 50}], "month")
    check("月线跨月分成 2 根", len(mo) == 2, str(len(mo)))
    check("月线不越年混并", mo[-1]["date"].startswith("2027-01"), mo[-1]["date"] if mo else "")
    check("period=day 原样返回", len(K.aggregate(daily, "day")) == 4)
    try:
        K.aggregate(daily, "year")
        check("非法 period 抛 ValueError", False)
    except ValueError:
        check("非法 period 抛 ValueError", True)

    # ==========================================================
    print("\nG. 旧接口不回归（1.x 兼容）")
    # ==========================================================
    for path in ("/api/dashboard", "/api/runs", "/api/indices", "/api/backtest", "/api/settings"):
        r = cli.get(path)
        check(f"{path} 仍可用（200）", r.status_code == 200, str(r.status_code))

    # ==========================================================
    # 清掉本脚本造的测试夹具（期号 2099...）。开头虽然也清了一次，
    # 但那是"准备"；不在这里收尾的话每跑一次就往 runs/predictions 里
    # 留一份假数据，页面上会看到一期 2099 年的报告。
    # ==========================================================
    try:
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM predictions WHERE run_id=%s", (run_id,))
            D._exec(conn, "DELETE FROM quotes_snap WHERE run_id=%s", (run_id,))
            D._exec(conn, "DELETE FROM runs WHERE run_id=%s", (run_id,))
            if CRED["temp"]:
                D._exec(conn, "DELETE FROM users WHERE username=%s", (CRED["temp"],))
                print(f"  [提示] 已删除临时账号 {CRED['temp']}")
    except Exception as e:  # noqa: BLE001  收尾失败不该判定验收失败
        print(f"  [提示] 测试夹具清理失败：{e}")

    # ==========================================================
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        for f in FAIL:
            print("  ✗ " + f)
    print("=" * 60)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
