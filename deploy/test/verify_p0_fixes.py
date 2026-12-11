#!/usr/bin/env python3
"""验证 P0-4（非有限浮点 → 非法 JSON）与 P0-5（市场映射兜底错误）修复。

P0-4：profit_factor 无亏损交易时不再产出 float("inf")；全局 JSON 清洗 + allow_nan=False。
P0-5：同花顺未知 market 码不再兜底成 HK；北交所（BJ）全链路支持（腾讯 bj / 东财 0.）；
      腾讯行情字段按市场区分（A股 f[47]/f[48] 是涨跌停价，不是股息率/52周高低）。

用法：
    DB_HOST=127.0.0.1 DB_PORT=13306 DB_USER=zstock DB_PASSWORD=<测试容器口令> DB_NAME=zstock \
    SF_ADMIN_PASSWORD=x python deploy/test/verify_p0_fixes.py
"""
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("SF_ADMIN_PASSWORD", "test_pwd_for_verify")
os.environ.setdefault("SF_ADMIN_USER", "admin")

import backtest as B  # noqa: E402
from services import jsonutil as JU  # noqa: E402
from services.providers import eastmoney as EM  # noqa: E402
from services.providers import tencent as TC  # noqa: E402
from services.providers import ths as THS  # noqa: E402

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        fail.append(label)


def strict_loads(text):
    """按浏览器 JSON.parse 的口径解析：Infinity / NaN 必须报错。"""
    def _bad(c):
        raise ValueError(f"非法 JSON 常量: {c}")
    return json.loads(text, parse_constant=_bad)


print("=" * 72)
print("A. infer_a_market：北交所号段（P0-5）")
print("=" * 72)
CASES = [
    ("600519", "SH"), ("688981", "SH"), ("900901", "SH"), ("601398", "SH"),
    ("000001", "SZ"), ("002085", "SZ"), ("300750", "SZ"), ("200011", "SZ"),
    ("920002", "BJ"), ("835185", "BJ"), ("430047", "BJ"), ("872808", "BJ"),
    ("873169", "BJ"), ("889900", "BJ"), ("830799", "BJ"),
]
for code, want in CASES:
    got = TC.infer_a_market(code)
    check(f"{code} → {want}", got == want, f"实际 {got}")
check("92 优先于 9（920002 不能判成 SH）", TC.infer_a_market("920002") == "BJ")

print("\n" + "=" * 72)
print("B. to_tencent_symbol / market_from_symbol")
print("=" * 72)
check("BJ → bj920002", TC.to_tencent_symbol("BJ", "920002") == "bj920002")
check("SH → sh600519", TC.to_tencent_symbol("SH", "600519") == "sh600519")
check("HK → hk00700", TC.to_tencent_symbol("HK", "00700") == "hk00700")
check("US → usAAPL", TC.to_tencent_symbol("US", "AAPL") == "usAAPL")
check("空市场按代码推断（北交所）", TC.to_tencent_symbol("", "835185") == "bj835185")
check("空市场按代码推断（沪）", TC.to_tencent_symbol("A", "600519") == "sh600519")
check("market_from_symbol(bj920002) = BJ", TC.market_from_symbol("bj920002") == "BJ")
check("market_from_symbol(hk00700) = HK", TC.market_from_symbol("hk00700") == "HK")
check("market_from_symbol(未知) = None", TC.market_from_symbol("xx123") is None)
check("kline_fq_supported(BJ) = False", TC.kline_fq_supported("BJ") is False)
check("kline_fq_supported(SH) = True", TC.kline_fq_supported("SH") is True)

print("\n" + "=" * 72)
print("C. 同花顺市场映射：未知码绝不兜底 HK（P0-5 核心）")
print("=" * 72)
check("17 → SH", THS.map_market(17, "600519") == "SH")
check("33 → SZ", THS.map_market(33, "000001") == "SZ")
check("未知码 + 沪市代码 → SH（不是 HK）", THS.map_market(99, "600519") == "SH")
check("未知码 + 深市代码 → SZ（不是 HK）", THS.map_market(None, "300750") == "SZ")
check("未知码 + 北交所代码 → BJ（不是 HK）", THS.map_market(62, "920002") == "BJ")
check("未知码 + 8 开头 → BJ", THS.map_market("?", "835185") == "BJ")
check("stock_type=hk → HK", THS.map_market(17, "00700", stock_type="hk") == "HK")
# 回归：旧实现会把这些判成 HK
for code, mkt_code in [("600519", 99), ("000001", 0), ("920002", 62)]:
    check(f"旧实现会误判 HK：{code}/{mkt_code} 现在不是 HK",
          THS.map_market(mkt_code, code) != "HK")

print("\n" + "=" * 72)
print("D. 东财 secid / secucode（北交所）")
print("=" * 72)
check("em_secid(BJ) = 0.920002", EM.em_secid("BJ", "920002") == "0.920002")
check("em_secid(SZ) = 0.000001", EM.em_secid("SZ", "000001") == "0.000001")
check("em_secid(SH) = 1.600519", EM.em_secid("SH", "600519") == "1.600519")
check("em_secid(HK) = 116.00700", EM.em_secid("HK", "00700") == "116.00700")
check("em_secid(空, 北交所代码) = 0.920002", EM.em_secid("", "920002") == "0.920002")
check("em_secucode(BJ) = 920002.BJ", EM.em_secucode("BJ", "920002") == "920002.BJ")

print("\n" + "=" * 72)
print("E. 腾讯行情字段按市场区分（真实网络）")
print("=" * 72)
q = TC.fetch_quotes_batch([("SH", "600519"), ("HK", "00700"), ("BJ", "920002")])
check("三市场行情都取到", len(q) == 3, f"实际 {sorted(q)}")
if "600519" in q:
    a = q["600519"]
    check("A股 PB 有值（f[46]）", a["pb"] is not None and a["pb"] > 0, f"pb={a['pb']}")
    check("A股 dividend_yield = None（f[47] 是涨停价）", a["dividend_yield"] is None,
          f"实际 {a['dividend_yield']}")
    check("A股 w52_high/low = None", a["w52_high"] is None and a["w52_low"] is None)
    if a["prev_close"]:
        ratio = a["limit_up"] / a["prev_close"] if a["limit_up"] else 0
        check("A股 limit_up ≈ 前收 ×1.1", abs(ratio - 1.1) < 0.01, f"实际 ×{ratio:.4f}")
        ratio_d = a["limit_down"] / a["prev_close"] if a["limit_down"] else 0
        check("A股 limit_down ≈ 前收 ×0.9", abs(ratio_d - 0.9) < 0.01, f"实际 ×{ratio_d:.4f}")
    check("A股 market 字段 = SH", a["market"] == "SH", a["market"])
if "00700" in q:
    h = q["00700"]
    check("港股 PB 有值（f[58]）", h["pb"] is not None and h["pb"] > 0, f"pb={h['pb']}")
    check("港股 dividend_yield 有值（f[47]）", h["dividend_yield"] is not None,
          f"实际 {h['dividend_yield']}")
    check("港股 w52_high > w52_low", (h["w52_high"] or 0) > (h["w52_low"] or 0),
          f"{h['w52_high']} / {h['w52_low']}")
    check("港股 limit_up = None（无涨跌停）", h["limit_up"] is None)
if "920002" in q:
    b = q["920002"]
    check("北交所行情取到（bj 前缀）", b["price"] is not None, f"price={b['price']}")
    check("北交所 PB 有值", b["pb"] is not None and b["pb"] > 0, f"pb={b['pb']}")
    check("北交所 market = BJ", b["market"] == "BJ", b["market"])
    if b["prev_close"] and b["limit_up"]:
        ratio = b["limit_up"] / b["prev_close"]
        check("北交所 limit_up ≈ 前收 ×1.3（30% 涨跌幅）", abs(ratio - 1.3) < 0.01,
              f"实际 ×{ratio:.4f}")
    # 与东财 f167 交叉验证
    det = EM.fetch_stock_detail("BJ", "920002")
    em_pb = det.get("pb")
    if em_pb and b["pb"]:
        check("北交所 PB 与东财 f167 一致（±5%）",
              abs(em_pb - b["pb"]) / b["pb"] < 0.05, f"腾讯 {b['pb']} / 东财 {em_pb}")
    else:
        print(f"   （跳过东财交叉验证：em_pb={em_pb}）")

print("\n" + "=" * 72)
print("F. 字段错位回归：A 股 f[46] 缺失时不得回退到 f[58]=0.0000")
print("=" * 72)
fake = ["1"] * 60
fake[1], fake[2], fake[3], fake[4] = "测试股", "600519", "10.00", "10.00"
fake[46] = ""          # A 股 PB 缺口
fake[58] = "0.0000"    # A 股该位置恒为 0，旧代码会回退成 PB=0.0
q_fake = TC.parse_quote('v_sh600519="' + "~".join(fake) + '"')
check("A 股 PB 缺口 → None（不是 0.0）", q_fake is not None and q_fake["pb"] is None,
      f"实际 {q_fake['pb'] if q_fake else 'parse 失败'}")
fake[46] = "7.05"
q_fake2 = TC.parse_quote('v_sh600519="' + "~".join(fake) + '"')
check("A 股 PB 正常时取 f[46]", q_fake2 is not None and q_fake2["pb"] == 7.05,
      f"实际 {q_fake2['pb'] if q_fake2 else 'parse 失败'}")
# 港股布局：f[46] 是英文名，必须取 f[58]
hk = ["1"] * 60
hk[1], hk[2], hk[3], hk[4] = "腾讯控股", "00700", "400.0", "395.0"
hk[46], hk[58] = "TENCENT", "2.19"
q_hk = TC.parse_quote('v_hk00700="' + "~".join(hk) + '"')
check("港股 PB 取 f[58]（f[46] 是英文名）", q_hk is not None and q_hk["pb"] == 2.19,
      f"实际 {q_hk['pb'] if q_hk else 'parse 失败'}")
check("港股 market 识别为 HK", q_hk is not None and q_hk["market"] == "HK")

print("\n" + "=" * 72)
print("G. 北交所 K 线（真实网络）+ 复权口径")
print("=" * 72)
rows = TC.fetch_kline("BJ", "920002", days=5, fq="qfq")
check("北交所 K 线有数据（旧代码拼 sz 前缀取不到）", len(rows) > 0, f"{len(rows)} 根")
if rows:
    r = rows[-1]
    check("K 线字段完整", all(k in r for k in ("date", "open", "close", "high", "low", "volume")),
          str(list(r.keys())))
    check("high >= low", r["high"] >= r["low"], f"{r['high']} / {r['low']}")

print("\n" + "=" * 72)
print("H. P0-4：profit_factor 不再产出 inf")
print("=" * 72)


def _mk_klines(n=60, price=10.0):
    out = []
    for i in range(n):
        d = f"2026-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}"
        p = price * (1 + i * 0.01)
        out.append({"date": d, "open": p, "close": p, "high": p * 1.01,
                    "low": p * 0.99, "volume": 1000})
    return out


# 全程持仓上涨 → 只有盈利交易、无亏损 → 旧代码 profit_factor = inf
klines = _mk_klines()
positions = [1 if i < 50 else 0 for i in range(60)]
res = B.backtest(klines, positions, init_cash=100000.0)
pf = res["stats"]["profit_factor"]
check("无亏损交易 → profit_factor 为 None（不是 inf）", pf is None, f"实际 {pf!r}")
check("profit_factor_note 说明原因", bool(res["stats"].get("profit_factor_note")),
      res["stats"].get("profit_factor_note", ""))
check("stats 中无任何非有限浮点",
      all(not (isinstance(v, float) and not math.isfinite(v))
          for v in res["stats"].values()),
      str({k: v for k, v in res["stats"].items()
           if isinstance(v, float) and not math.isfinite(v)}))
text = JU.dumps(res, ensure_ascii=False)
check("回测结果序列化后是合法 JSON（浏览器可解析）", strict_loads(text) is not None)
check("序列化结果中 profit_factor 为 null",
      strict_loads(text)["stats"]["profit_factor"] is None)

# 有盈有亏时仍正常给比值（前 30 根涨、后 30 根跌；两段持仓 → 一盈一亏）
klines2 = _mk_klines(60, 10.0)
for i in range(30, 60):
    p = 10.0 * (1 - (i - 30) * 0.01)
    klines2[i].update({"open": p, "close": p, "high": p * 1.01, "low": p * 0.99})
pos2 = [1] * 20 + [0] * 10 + [1] * 15 + [0] * 15
res2 = B.backtest(klines2, pos2, init_cash=100000.0)
pf2 = res2["stats"]["profit_factor"]
check("有盈有亏 → profit_factor 为有限正数",
      isinstance(pf2, float) and math.isfinite(pf2) and pf2 > 0, f"实际 {pf2!r}")
check("有盈有亏时 note 为空", res2["stats"].get("profit_factor_note") == "",
      repr(res2["stats"].get("profit_factor_note")))
check("有盈有亏时已平仓 2 笔", res2["stats"]["n_trades"] == 2, f"实际 {res2['stats']['n_trades']}")

print("\n" + "=" * 72)
print("I. P0-4：全局 JSON 安全网")
print("=" * 72)
payload = {"inf": float("inf"), "ninf": float("-inf"), "nan": float("nan"),
           "ok": 1.5, "nested": {"a": [float("inf"), 2.0]}, "s": "文本", "n": None}
s = JU.dumps(payload)
check("jsonutil.dumps 输出合法 JSON", strict_loads(s) is not None)
parsed = strict_loads(s)
check("inf/-inf/nan → null", parsed["inf"] is None and parsed["ninf"] is None
      and parsed["nan"] is None)
check("正常值不受影响", parsed["ok"] == 1.5 and parsed["s"] == "文本" and parsed["n"] is None)
check("嵌套结构内的 inf 也被清洗", parsed["nested"]["a"] == [None, 2.0])

if os.environ.get("DB_HOST"):
    from app import create_app
    import db as D
    app = create_app()
    c = app.test_client()
    # 库内 users 表是唯一权威：长期环境里管理员口令可能已在页面内改过，
    # env 的 SF_ADMIN_PASSWORD 不再匹配。不赌 env —— 失败就自建临时账号，收尾删除。
    # 绝不重置真实管理员口令（见 CHANGELOG「M4 坑」）。
    TEMP_USER, TEMP_PW = "__verify_p0fixes__", "P0f#verify2026"
    login_user = os.environ.get("SF_ADMIN_USER", "admin")
    login_pw = os.environ["SF_ADMIN_PASSWORD"]
    r = c.post("/api/login", json={"username": login_user, "password": login_pw})
    temp_created = False
    if r.status_code != 200:
        # 注意：ensure_admin_user 在库内已有账号时返回 "exists" 且不动库，必须直接 upsert
        with D.get_conn() as conn:
            D._exec(conn, "DELETE FROM users WHERE username=%s", (TEMP_USER,))
        D.upsert_user(TEMP_USER, D._hash_password(TEMP_PW), note="verify_p0_fixes 临时账号")
        temp_created = True
        login_user, login_pw = TEMP_USER, TEMP_PW
        r = c.post("/api/login", json={"username": login_user, "password": login_pw})
        print(f"  [提示] env 口令登录失败，已改用临时账号 {TEMP_USER}")
    check("登录 → 200", r.status_code == 200, f"实际 {r.status_code}")
    # 直接验证 provider：非有限值经 jsonify 后必须是 null
    with app.test_request_context():
        from flask import jsonify
        raw = jsonify(payload).get_data(as_text=True)
    check("Flask jsonify 输出合法 JSON（旧实现会输出 Infinity/NaN）",
          strict_loads(raw) is not None, raw[:120])
    check("jsonify 后 inf → null", strict_loads(raw)["inf"] is None)
    # 端点仍正常
    r = c.get("/api/backtest")
    check("GET /api/backtest → 200", r.status_code == 200, f"实际 {r.status_code}")
    check("/api/backtest 响应是合法 JSON", strict_loads(r.get_data(as_text=True)) is not None)
    r = c.get("/api/market/sessions")
    check("GET /api/market/sessions → 200", r.status_code == 200, f"实际 {r.status_code}")
    if temp_created:
        try:
            with D.get_conn() as conn:
                D._exec(conn, "DELETE FROM users WHERE username=%s", (TEMP_USER,))
            print(f"  [提示] 已删除临时账号 {TEMP_USER}")
        except Exception as e:  # noqa: BLE001  收尾失败不该判定验收失败
            print(f"  [提示] 临时账号清理失败：{e}")
else:
    print("   （跳过 Flask 部分：未设置 DB_HOST）")

print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print("全部通过：北交所全链路、同花顺映射、字段按市场区分、非有限值清洗均正常。")
print("=" * 72)
