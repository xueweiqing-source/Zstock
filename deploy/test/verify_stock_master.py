#!/usr/bin/env python3
"""stock_master 全量个股主数据验收脚本

覆盖：
A. 拼音首字母（services/pinyin.py）：常用股票名逐条核对、非汉字/生僻字/空串不崩、
   拼音键与首字母串的区别
B. schema 契约：6 个新列 + 2 个新索引（idx_sm_pinyin / idx_sm_market）真实存在
C. DAO 行为：upsert 幂等、热点字段全覆盖语义、COALESCE 不洗掉已有行业/英文名、
   搜索四路命中（代码前缀 / 名称 / 拼音 / 行业）、代码前缀优先排序、市场过滤含北交所、
   分页与 sort 白名单、count、status 过滤、退市标记（只标本轮未出现的）、stats
D. API：/api/pool/stocks（列表 / 市场 / 热点 / 搜索 / 分页上限 / 非法 sort 不报错 /
   status=all）、/api/pool/stats、/api/pool/sync（CSRF 校验 + 限流）、匿名 401
E. 同步脚本护栏：热点池为空必须中止整轮（否则清空 is_hot）；
   某市场分页失败时不得标记退市（否则大批正常标的被误标）

用法：
    docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_stock_master.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "deploy"))
sys.path.insert(0, str(ROOT / "deploy" / "test"))

from _guard import require_test_db  # noqa: E402

require_test_db("verify_stock_master.py")

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")
if not os.environ.get("DB_HOST"):
    print("[错误] 需要 MySQL：设置 DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME")
    sys.exit(2)

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))


# 验收夹具：覆盖 A 股（含北交所）、港股、ST、无拼音的场景
FIXTURES = [
    {"code": "600519", "market": "SH", "name": "贵州茅台", "name_pinyin": "GZMT",
     "currency": "CNY", "industry": "白酒", "list_date": "2001-08-27",
     "status": "active", "is_hot": 1, "hot_rank": 1, "hot_source": "人气榜",
     "synced_at": "2026-12-08 08:00:00"},
    {"code": "300750", "market": "SZ", "name": "宁德时代", "name_pinyin": "NDSD",
     "currency": "CNY", "industry": "电池", "list_date": "2018-06-11",
     "status": "active", "is_hot": 1, "hot_rank": 2, "hot_source": "同花顺热股",
     "synced_at": "2026-12-08 08:00:00"},
    {"code": "000010", "market": "SZ", "name": "*ST美丽", "name_pinyin": "*STML",
     "currency": "CNY", "industry": "环保", "is_st": 1,
     "status": "active", "is_hot": 0, "hot_rank": None, "hot_source": None,
     "synced_at": "2026-12-08 08:00:00"},
    {"code": "00700", "market": "HK", "name": "腾讯控股", "name_pinyin": "TXKG",
     "currency": "HKD", "industry": "软件服务",
     "status": "active", "is_hot": 1, "hot_rank": 1, "hot_source": "成交额榜（热度代理）",
     "synced_at": "2026-12-08 08:00:00"},
    {"code": "920002", "market": "BJ", "name": "万达轴承", "name_pinyin": "WDZC",
     "currency": "CNY", "industry": "通用设备",
     "status": "active", "is_hot": 0, "hot_rank": None, "hot_source": None,
     "synced_at": "2026-12-08 08:00:00"},
    {"code": "000003", "market": "SZ", "name": "PT金田A", "name_pinyin": "PTJTA",
     "currency": "CNY", "status": "suspended",
     "synced_at": "2026-12-08 08:00:00"},
]


def main() -> int:
    import db as D

    D.init_db()

    # ==========================================================
    print("\nA. 拼音首字母（services/pinyin.py）")
    # ==========================================================
    from services.pinyin import first_letter, initials, pinyin_key

    cases = {
        "贵州茅台": "GZMT", "宁德时代": "NDSD", "招商银行": "ZSYX",
        "紫金矿业": "ZJKY", "长江电力": "CJDL", "中国平安": "ZGPA",
        "比亚迪": "BYD", "隆基绿能": "LJLN", "*ST海航": "*STHH",
        "TCL科技": "TCLKJ", "小米集团-W": "XMJT-W",
    }
    for name, want in cases.items():
        got = initials(name)
        check(f"拼音 {name} → {want}", got == want, f"实际 {got}")

    check("空串 → 空串", initials("") == "")
    check("纯英文大写", initials("abc") == "ABC")
    check("数字保留", initials("360") == "360")
    check("pinyin_key 丢非汉字", pinyin_key("TCL科技") == "KJ", pinyin_key("TCL科技"))
    check("单字 贵 → G", first_letter("贵") == "G")
    # 生僻字（GBK 编不出来）不猜测
    rare = first_letter("𠀀")
    check("GBK 外生僻字返回空不猜", rare == "", repr(rare))

    # ==========================================================
    print("\nB. schema 契约")
    # ==========================================================
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DESC stock_master")
        cols = {r["Field"] for r in cur.fetchall()}
        cur.execute("SHOW INDEX FROM stock_master")
        idx = {r["Key_name"] for r in cur.fetchall()}

    for col in ("name_pinyin", "name_en", "lot_size", "is_st", "hot_source", "synced_at"):
        check(f"列 {col} 存在", col in cols)
    check("索引 idx_sm_pinyin 存在", "idx_sm_pinyin" in idx)
    check("索引 idx_sm_market 存在", "idx_sm_market" in idx)
    check("旧索引 idx_sm_hot 保留", "idx_sm_hot" in idx)

    # ==========================================================
    print("\nC. DAO 行为")
    # ==========================================================
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM stock_master WHERE market IN ('SH','SZ','BJ','HK')")

    n1 = D.upsert_stock_master(FIXTURES)
    check("首次写入 6 行", n1 == 6, str(n1))
    n2 = D.upsert_stock_master(FIXTURES)
    check("重复写入幂等（不增行）", n2 == 6 and D.count_stocks() + D.count_stocks(status="suspended") >= 6,
          f"{n2}")

    row = D.search_stocks("600519", limit=5)
    check("代码精确命中", bool(row) and row[0]["code"] == "600519", str(row[:1]))

    # COALESCE：行业 / 英文名 / 每手股数 传 None 不应洗掉已有值
    D.upsert_stock_master([{"code": "600519", "market": "SH", "name": "贵州茅台",
                            "name_pinyin": "GZMT", "industry": None, "name_en": None,
                            "lot_size": None, "synced_at": "2026-12-08 09:00:00"}])
    row = D.search_stocks("600519", limit=1)[0]
    check("COALESCE 保留原行业", row["industry"] == "白酒", str(row["industry"]))

    # 热点字段全覆盖语义：把茅台的 is_hot 显式写成 0 必须生效（不是"忽略"）
    D.upsert_stock_master([{"code": "600519", "market": "SH", "name": "贵州茅台",
                            "name_pinyin": "GZMT", "is_hot": 0, "hot_rank": None,
                            "hot_source": None, "synced_at": "2026-12-08 09:00:00"}])
    row = D.search_stocks("600519", limit=1)[0]
    check("is_hot 可被显式清零（全覆盖语义）", int(row["is_hot"]) == 0, str(row["is_hot"]))
    # 复原，后续用例需要热点
    D.upsert_stock_master([FIXTURES[0]])

    check("拼音命中 GZMT", any(r["code"] == "600519" for r in D.search_stocks("GZMT")),
          str([r["code"] for r in D.search_stocks("GZMT")]))
    check("拼音前缀命中 GZM", any(r["code"] == "600519" for r in D.search_stocks("GZM")))
    check("名称模糊命中 茅台", any(r["code"] == "600519" for r in D.search_stocks("茅台")))
    check("行业命中 白酒", any(r["code"] == "600519" for r in D.search_stocks("白酒")))
    check("港股搜索命中 腾讯", any(r["code"] == "00700" for r in D.search_stocks("腾讯")))
    check("搜不到时返回空列表", D.search_stocks("ZZZZ不存在") == [])

    # 市场过滤：A 股口径必须含北交所
    a_codes = {r["code"] for r in D.search_stocks("万达", market=("SH", "SZ", "BJ"))}
    check("A 股口径含北交所", "920002" in a_codes, str(a_codes))
    hk_only = {r["code"] for r in D.search_stocks("腾讯", market=("HK",))}
    check("港股口径只出港股", hk_only == {"00700"}, str(hk_only))

    # 排序：代码前缀命中优先于热点
    ordered = D.search_stocks("0", limit=10)
    if ordered:
        first_is_prefix = ordered[0]["code"].startswith("0")
        check("代码前缀命中优先", first_is_prefix, str([r["code"] for r in ordered[:3]]))

    hot_rows = D.list_hot_stocks()
    check("热点列表只含 is_hot=1", all(int(r["is_hot"]) == 1 for r in hot_rows), str(len(hot_rows)))
    check("热点排序按 hot_rank", [r["hot_rank"] for r in hot_rows] ==
          sorted([r["hot_rank"] for r in hot_rows]), str([r["hot_rank"] for r in hot_rows]))

    # 分页与 sort 白名单
    p1 = D.list_stocks(limit=2, offset=0)
    p2 = D.list_stocks(limit=2, offset=2)
    check("分页返回不重叠", bool(p1) and bool(p2) and not ({r["code"] for r in p1} & {r["code"] for r in p2}),
          f"{[r['code'] for r in p1]} vs {[r['code'] for r in p2]}")
    check("非法 sort 回落 code 不报错", isinstance(D.list_stocks(sort="'; DROP TABLE--"), list))
    check("count_stocks 与列表口径一致",
          D.count_stocks() == len(D.list_stocks(limit=1000)))
    check("count_stocks(status=all) >= active",
          D.count_stocks(status="all") >= D.count_stocks())

    # status 过滤：suspended 的 PT金田A 不该出现在默认列表
    active_codes = {r["code"] for r in D.list_stocks(limit=1000)}
    check("停牌标的不在默认列表", "000003" not in active_codes, str(sorted(active_codes)))
    susp = D.search_stocks("PT金田", status="all")
    check("status=all 能查到停牌标的", any(r["code"] == "000003" for r in susp), str(susp))

    # 退市标记：只标 synced_at 早于本轮时间戳的 active 标的
    # 语义是 `synced_at < run_started_at`，所以本轮写过的（synced_at == started）必须不被标
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE stock_master SET status='active'")
    marked = D.mark_delisted_by_sync("HK", "2026-12-08 08:00:00")   # 等于 synced_at
    check("同期同步的不被误标退市", marked == 0, str(marked))
    marked2 = D.mark_delisted_by_sync("HK", "2026-12-08 09:00:00")  # 晚于 synced_at
    check("早于阈值的被标退市", marked2 >= 1, str(marked2))
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE stock_master SET status='active' WHERE status='delisted'")

    stats = {r["market"]: r for r in D.stock_master_stats()}
    check("stats 含 active/suspended 分列",
          "active" in stats.get("SH", {}) and "suspended" in stats.get("SH", {}), str(stats.get("SH")))
    check("stats 统计了拼音覆盖", int(stats.get("SH", {}).get("with_pinyin", 0)) >= 1)

    # ==========================================================
    print("\nD. API（/api/pool/*）")
    # ==========================================================
    from app import create_app
    app = create_app()
    app.config["TESTING"] = True
    cli = app.test_client()

    check("匿名 /api/pool/stocks 401", cli.get("/api/pool/stocks").status_code == 401)

    r = cli.post("/api/login", json={"username": os.environ.get("SF_ADMIN_USER", "admin"),
                                    "password": os.environ["SF_ADMIN_PASSWORD"]})
    check("登录成功", r.status_code == 200, r.get_data(as_text=True)[:120])
    csrf = (r.get_json() or {}).get("csrf_token", "")

    r = cli.get("/api/pool/stocks")
    body = r.get_json() or {}
    check("列表 200", r.status_code == 200, str(r.status_code))
    check("含 total/items/page", all(k in body for k in ("total", "items", "page")))
    check("含 sync_at 字段", "sync_at" in body)
    if body.get("items"):
        it = body["items"][0]
        for f in ("code", "market", "name", "name_pinyin", "is_hot", "status"):
            check(f"列表项含 {f}", f in it, str(list(it)))

    r = cli.get("/api/pool/stocks?page_size=500")
    check("page_size 上限收敛到 100",
          (r.get_json() or {}).get("page_size") == 100,
          str((r.get_json() or {}).get("page_size")))

    r = cli.get("/api/pool/stocks?market=a")
    body_a = r.get_json() or {}
    a_markets = {i["market"] for i in body_a.get("items") or []}
    check("market=a 只出 A 股三市场", a_markets <= {"SH", "SZ", "BJ"}, str(a_markets))

    r = cli.get("/api/pool/stocks?market=xx")
    check("非法市场 400", r.status_code == 400, str(r.status_code))

    r = cli.get("/api/pool/stocks?hot=1")
    hot_items = (r.get_json() or {}).get("items") or []
    check("hot=1 只回热点", all(int(i["is_hot"]) == 1 for i in hot_items), str(len(hot_items)))

    r = cli.get("/api/pool/stocks?q=GZMT")
    got = (r.get_json() or {}).get("items") or []
    check("API 拼音搜索命中", any(i["code"] == "600519" for i in got), str([i["code"] for i in got]))

    r = cli.get("/api/pool/stocks?q=600519")
    got = (r.get_json() or {}).get("items") or []
    check("API 代码搜索命中", got and got[0]["code"] == "600519", str([i["code"] for i in got]))

    # 搜索的 total 不能被 page_size 截断成"共 N 条"，命中过多时要标 truncated
    r = cli.get("/api/pool/stocks?q=0&page_size=1")
    body = r.get_json() or {}
    check("搜索 total >= 返回条数", int(body.get("total") or 0) >= len(body.get("items") or []),
          f"total={body.get('total')} items={len(body.get('items') or [])}")
    check("搜索命中多条时 page_size 生效", len(body.get("items") or []) == 1,
          str(len(body.get("items") or [])))

    r = cli.get("/api/pool/stocks?q=完全不存在的名字")
    body = r.get_json() or {}
    check("搜不到返回空 + hint", (body.get("items") == []) and bool(body.get("hint")), str(body)[:120])

    r = cli.get("/api/pool/stocks?sort=drop%20table")
    check("非法 sort 不报错", r.status_code == 200, str(r.status_code))

    r = cli.get("/api/pool/stocks?status=all")
    codes = {i["code"] for i in (r.get_json() or {}).get("items") or []}
    check("status=all 可见停牌标的", "000003" in codes, str(sorted(codes))[:120])

    r = cli.get("/api/pool/stats")
    st = r.get_json() or {}
    check("stats 200 且含 markets", r.status_code == 200 and isinstance(st.get("markets"), list))
    if st.get("markets"):
        check("stats 分市场含 active 字段", "active" in st["markets"][0], str(st["markets"][0]))

    # POST /sync：CSRF 必填
    r = cli.post("/api/pool/sync", json={"markets": "A"})
    check("POST /sync 无 CSRF → 403", r.status_code == 403, str(r.status_code))

    r = cli.post("/api/pool/sync", json={"markets": "XX"},
                 headers={"X-CSRF-Token": csrf})
    check("POST /sync 非法市场 400", r.status_code == 400, str(r.status_code))

    # ==========================================================
    print("\nE. 同步脚本护栏")
    # ==========================================================
    import sync_stock_master as S

    # E1：热点池为空必须中止（否则 is_hot 全覆盖写会把股票池清空）
    orig_pool = S.build_stock_pool
    S.build_stock_pool = lambda: {"pool": [], "notes": ["模拟：源全部不可用"]}
    try:
        S.build_hot_map()
        check("热点池为空时抛错中止", False, "未抛错")
    except RuntimeError as e:
        check("热点池为空时抛错中止", "中止" in str(e), str(e)[:60])
    finally:
        S.build_stock_pool = orig_pool

    # E2：某市场分页失败时不得标记退市
    import services.providers.eastmoney as EM

    calls = {"n": 0}

    def fake_list(market, page=1, page_size=100):
        calls["n"] += 1
        if page == 1:
            return ([{"code": "600519", "market": "SH", "name": "贵州茅台",
                      "industry": "白酒", "list_date": None, "has_quote": True}], 500)
        return ([], 500)          # 第 2 页起全空 → 失败页

    orig_list = EM.fetch_stock_list
    EM.fetch_stock_list = fake_list
    delist_calls = {"n": 0}
    orig_delist = D.mark_delisted_by_sync
    D.mark_delisted_by_sync = lambda *a, **k: (delist_calls.__setitem__("n", delist_calls["n"] + 1), 0)[1]
    try:
        res = S.sync_market("A", {("SH", "600519"): (1, "人气榜")}, max_pages=3,
                            dry_run=True, delist=True)
        check("分页失败 → complete=False", res["complete"] is False, str(res))
        check("分页失败 → 不调退市标记", delist_calls["n"] == 0, str(delist_calls))
    finally:
        EM.fetch_stock_list = orig_list
        D.mark_delisted_by_sync = orig_delist

    # E3：无报价标的落 suspended（东财清单含已退市股）
    def fake_list2(market, page=1, page_size=100):
        if page == 1:
            return ([{"code": "000003", "market": "SZ", "name": "PT金田A",
                      "industry": None, "list_date": None, "has_quote": False}], 1)
        return ([], 1)

    EM.fetch_stock_list = fake_list2
    try:
        with D.get_conn() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM stock_master WHERE code='000003'")
        S.sync_market("A", {}, max_pages=1, dry_run=False, delist=False)
        with D.get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM stock_master WHERE code='000003' AND market='SZ'")
            rs = D._rows(cur)
        check("无报价标的落 suspended", bool(rs) and rs[0]["status"] == "suspended", str(rs))
    finally:
        EM.fetch_stock_list = orig_list

    # 收尾：清掉本脚本夹具，避免污染测试库
    with D.get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM stock_master WHERE code IN "
                    "('600519','300750','000010','00700','920002','000003')")

    print("\n" + "=" * 68)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "，".join(FAIL))
    print("=" * 68)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
