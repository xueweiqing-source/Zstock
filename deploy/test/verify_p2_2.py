#!/usr/bin/env python3
"""验证 P2-2 东财限流治理

覆盖：
A. 熔断**指数退避**：连续打开 600s → 1200s → … → 3600s 封顶；一次成功即清零；
   `peek()` 只读不消耗 half_open 试探名额，`allow()` 才消耗
B. 降级链重排（腾讯为主、东财为辅）：腾讯覆盖充分时**东财一次都不调**；
   腾讯缺项时东财只补缺并按名字去重；东财熔断期间调用次数为 0
C. `NO_PROXY` 直连通道：国内三域（eastmoney / gtimg / 10jqka）直连，
   境外 RSS 走代理——限流治理不能把国内源也塞进代理出口 IP
D. 端到端：东财全挂（打桩返回空 + 熔断打开）时 `index_cards()` 仍 19 张卡片、
   无 0 值、无 >2s 尖峰（连测 10 次）
E. 真实链路冒烟（不打桩）：当前环境下 `index_cards()` 的实际卡片数 / 缺失数 / 耗时

为什么必须守这些：
    东财 push2 是 **IP 级**限流。旧实现冷却固定 120s，等于每两分钟准时去敲 5 次
    "报到"，失败再开 120s —— 用固定周期不断刷新对端的封禁窗口，自己喂自己。
    验收要看的不是"能不能显示"，而是**被限流期间我们有没有停止骚扰它**，
    以及停手之后首页是不是照样全量有价。

用法：
    docker compose exec -T -e DB_HOST=mysql web python deploy/test/verify_p2_2.py

只读：不写任何业务表（`index_daily` 只 SELECT），因此不要求测试库。
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("SF_NEWS_SCHEDULER", "0")

import config as C                                          # noqa: E402
from services.providers.base import CircuitBreaker, breaker  # noqa: E402
from services.providers import eastmoney as EM              # noqa: E402
from services.providers import pool as P                    # noqa: E402
from services.providers import tencent as TC                # noqa: E402
from services import indices as IDX                         # noqa: E402

fail = []


def check(label, cond, extra=""):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  [{extra}]" if extra and not cond else
                                                  (f"  {extra}" if extra else "")))
    if not cond:
        fail.append(label)


def head(t):
    print("\n" + "=" * 72)
    print(t)
    print("=" * 72)


# ============================================================
# A. 熔断指数退避
# ============================================================
head("A. 熔断指数退避（600 → 1200 → 2400 → 3600 封顶）")

check("配置：基数 600s", C.CB_COOLDOWN_SECONDS == 600, str(C.CB_COOLDOWN_SECONDS))
check("配置：上限 3600s", C.CB_COOLDOWN_MAX_SECONDS == 3600, str(C.CB_COOLDOWN_MAX_SECONDS))
check("配置：退避因子 2.0", float(C.CB_BACKOFF_FACTOR) == 2.0, str(C.CB_BACKOFF_FACTOR))

# 用独立实例，别把全局 breaker 的东财状态搞乱
cb = CircuitBreaker(fail_threshold=3, cooldown=600, half_open_max=1,
                    cooldown_max=3600, backoff_factor=2.0)
H = "limit.test"
for _ in range(3):
    cb.record_failure(H)
s1 = cb.status()["open_hosts"][H]
check("首次打开：opens=1 / cooldown=600", s1["opens"] == 1 and s1["cooldown"] == 600.0, str(s1))

cb.record_failure(H)          # 仍失败 → 重新打开并加倍
s2 = cb.status()["open_hosts"][H]
check("第二次连续打开：cooldown=1200", s2["opens"] == 2 and s2["cooldown"] == 1200.0, str(s2))

cb.record_failure(H)
s3 = cb.status()["open_hosts"][H]
check("第三次连续打开：cooldown=2400", s3["opens"] == 3 and s3["cooldown"] == 2400.0, str(s3))

cb.record_failure(H)
s4 = cb.status()["open_hosts"][H]
check("第四次连续打开：封顶 3600（4800 被夹住）",
      s4["opens"] == 4 and s4["cooldown"] == 3600.0, str(s4))

cb.record_failure(H)
s5 = cb.status()["open_hosts"][H]
check("继续失败不越界：仍 3600", s5["cooldown"] == 3600.0, str(s5))

# peek 只读：冷却期满后连续 peek 不应消耗试探名额
cb._opened_at[H] = time.time() - 3601
peeks = [cb.peek(H)[0] for _ in range(3)]
check("peek() 只读：连续 3 次都放行且不消耗名额", all(peeks), str(peeks))
check("peek 不改变 opens", cb.status()["open_hosts"][H]["opens"] == s5["opens"])
ok1, r1 = cb.allow(H)
ok2, r2 = cb.allow(H)
check("allow() 消耗名额：第一次放行(half_open)、第二次拒绝",
      ok1 and not ok2, f"{r1} / {r2}")
check("名额用尽 → 重新冷却并加倍退避",
      cb.status()["open_hosts"][H]["opens"] == s5["opens"] + 1,
      str(cb.status()["open_hosts"][H]))

cb.record_success(H)
_st_ok = cb.status()
check("一次成功 → 熔断关闭、失败计数与退避次数同时清零",
      _st_ok["open_hosts"] == {} and _st_ok["fail_counts"] == {}, str(_st_ok))

# 复位后再故障 → 从基础冷却重新开始（不背历史惩罚）
for _ in range(3):
    cb.record_failure(H)
check("复位后再次打开：冷却回到 600（不背历史惩罚）",
      cb.status()["open_hosts"][H]["cooldown"] == 600.0,
      str(cb.status()["open_hosts"][H]))

# ============================================================
# B. 降级链重排：腾讯为主、东财为辅
# ============================================================
head("B. 降级链：腾讯为主、东财为辅")

_em_real = EM.fetch_index_batch
_tc_real = TC.fetch_index_batch
_breadth_real = EM.fetch_breadth
_em_calls = {"n": 0}


def _em_spy(secmap):
    _em_calls["n"] += 1
    return _em_real(secmap)


def _fake_row(name, price=100.0):
    return {"name": name, "price": price, "change_pct": 1.0, "change": 1.0,
            "open": 99.0, "prev_close": 99.0, "high": 101.0, "low": 98.0,
            "quote_time_raw": "20261211103000", "code": "000001",
            "volume_wan": None, "amount_yi": None, "source": C.SRC_TENCENT}


try:
    P.EM.fetch_index_batch = _em_spy

    # B1 腾讯覆盖全部 A 股指数 → 东财 0 次
    names = list(P.MARKET_SECS["a_shares"].values())
    P.TC.fetch_index_batch = lambda codes: [_fake_row(n) for n in names]
    breaker.record_success(P.EM_QUOTE_HOST)      # 确保东财"可用"，验证的是顺序而非熔断
    _em_calls["n"] = 0
    rows = P._indices_with_fallback("a_shares")
    check("腾讯全覆盖时东财 0 次调用", _em_calls["n"] == 0, f"实际 {_em_calls['n']} 次")
    check("返回腾讯的 5 个指数", len(rows) == 5 and all(r["source"] == C.SRC_TENCENT for r in rows),
          str([(r["name"], r.get("source")) for r in rows]))

    # B2 腾讯缺 2 个 → 东财只补缺，且按名字去重
    short = names[:3]
    _em_calls["n"] = 0
    P.TC.fetch_index_batch = lambda codes: [_fake_row(n) for n in short]
    P.EM.fetch_index_batch = lambda secmap: (
        _em_calls.__setitem__("n", _em_calls["n"] + 1)
        or [_fake_row(n, 200.0) for n in names])       # 东财故意多吐全部 5 个
    rows = P._indices_with_fallback("a_shares")
    got = [r["name"] for r in rows]
    check("腾讯缺项时才问东财（1 次）", _em_calls["n"] == 1, f"{_em_calls['n']} 次")
    check("东财多吐的不重复追加，最终仍是 5 个且无重名",
          len(rows) == 5 and len(set(got)) == 5, str(got))

    # B3 东财熔断中 → 一次都不调
    P.EM.fetch_index_batch = _em_spy
    for _ in range(C.CB_FAIL_THRESHOLD):
        breaker.record_failure(P.EM_QUOTE_HOST)
    ok, reason = breaker.peek(P.EM_QUOTE_HOST)
    check("东财熔断已打开", not ok, reason)
    _em_calls["n"] = 0
    P.TC.fetch_index_batch = lambda codes: [_fake_row(names[0])]   # 腾讯只给 1 个
    rows = P._indices_with_fallback("a_shares")
    check("熔断期间东财 0 次调用（不再徒劳敲门）", _em_calls["n"] == 0, f"{_em_calls['n']} 次")
    check("腾讯缺的部分如实缺着（不估算、不编）", len(rows) == 1, str([r["name"] for r in rows]))

    # B4 成交额 / 涨跌家数：熔断中直接跳过（三个请求不该去撞冷却期的墙）
    _em_calls["n"] = 0
    P.TC.fetch_index_batch = lambda codes: [_fake_row(n) for n in names]
    idx = P._fetch_indices_batched(["a_shares"]).get("a_shares") or []
    turnover = P._fetch_turnover()
    breadth = P._fetch_breadth()
    check("熔断期间 A 股分组仍返回指数", len(idx) == 5, str(len(idx)))
    check("熔断期间成交额/涨跌家数如实为空（跳过而非空转）",
          turnover == {} and breadth == {}, f"{turnover} / {breadth}")
    check("熔断期间东财调用仍为 0（含成交额与家数）", _em_calls["n"] == 0, f"{_em_calls['n']} 次")

    # B5 批量化：5 个分组只发 1 次腾讯 + 1 次东财
    _em_calls["n"] = 0
    tc_calls = {"n": 0}

    def _tc_spy(codes):
        tc_calls["n"] += 1
        return [_fake_row(n) for n in codes.values()]

    P.TC.fetch_index_batch = _tc_spy
    breaker.record_success(P.EM_QUOTE_HOST)

    def _em_fill(secmap):                  # 东财把这批缺项全部补齐
        _em_calls["n"] += 1
        return [_fake_row(n) for n in secmap.values()]

    P.EM.fetch_index_batch = _em_fill
    groups = P._fetch_indices_batched(list(P.INDEX_GROUPS))
    total_expected = sum(len(P.MARKET_SECS[g]) for g in P.INDEX_GROUPS)
    check("5 个分组：腾讯只发 1 次请求", tc_calls["n"] == 1, f"{tc_calls['n']} 次")
    check("5 个分组：东财只发 1 次补缺请求", _em_calls["n"] == 1, f"{_em_calls['n']} 次")
    check(f"5 个分组取满（共 {total_expected} 个指数）",
          sum(len(v) for v in groups.values()) == total_expected,
          str({k: len(v) for k, v in groups.items()}))
    P.EM.fetch_index_batch = _em_real

finally:
    P.EM.fetch_index_batch = _em_real
    P.TC.fetch_index_batch = _tc_real
    P.EM.fetch_breadth = _breadth_real
    breaker.record_success(P.EM_QUOTE_HOST)      # 收尾复位，别影响后续脚本

# ============================================================
# C. NO_PROXY 直连通道
# ============================================================
head("C. NO_PROXY 直连通道（国内源不能走代理出口 IP）")

from requests.utils import should_bypass_proxies   # noqa: E402

proxy_on = bool(os.environ.get("HTTP_PROXY") or os.environ.get("HTTPS_PROXY"))
no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
print(f"   HTTP_PROXY={os.environ.get('HTTP_PROXY', '')}  NO_PROXY={no_proxy}")

if not proxy_on:
    check("未配置代理（直连环境）：本组跳过", True)
else:
    domestic = [
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        "https://push2his.eastmoney.com/api/qt/stock/kline/get",
        "https://qt.gtimg.cn/q=sh000001",
        "https://d.10jqka.com.cn/v6/line/hs_600519/01/today.js",
    ]
    overseas = ["https://news.google.com/rss/search?q=x", "https://www.ft.com/rss/home"]
    for u in domestic:
        check(f"直连：{u.split('/')[2]}", should_bypass_proxies(u, None) is True)
    for u in overseas:
        check(f"走代理：{u.split('/')[2]}", should_bypass_proxies(u, None) is False)

# ============================================================
# D. 端到端：东财全挂时首页指数仍全量有价
# ============================================================
head("D. 端到端：东财全挂（打桩 + 熔断）下 index_cards()")

expected = len(IDX._expected_indices())
print(f"   应出卡片数（_expected_indices）= {expected}")

with_outage_max = 0.0
with_outage_cards = 0
with_outage_missing = []

_em_batch_real = EM.fetch_index_batch
_em_breadth_real = EM.fetch_breadth
_tc_batch_real = TC.fetch_index_batch
try:
    # 东财全挂：批量与家数都返回空（等价于被限流时的实际返回）
    EM.fetch_index_batch = lambda secmap: []
    EM.fetch_breadth = lambda secmap: {}
    P.EM.fetch_index_batch = EM.fetch_index_batch
    P.EM.fetch_breadth = EM.fetch_breadth
    for _ in range(C.CB_FAIL_THRESHOLD):
        breaker.record_failure(P.EM_QUOTE_HOST)

    from services.providers.base import cache
    for i in range(10):
        cache.clear()                       # 每次都走真实链路，不吃 TTL
        t = time.time()
        r = IDX.index_cards()
        d = time.time() - t
        with_outage_max = max(with_outage_max, d)
        if i == 0:
            with_outage_cards = len(r["items"])
            with_outage_missing = [(x["name"], x.get("price")) for x in r["items"]
                                   if x.get("price") in (None, 0)]

    check("东财全挂：19 张卡片一张不少",
          with_outage_cards == expected, f"{with_outage_cards} / {expected}")
    check("东财全挂：零 0 值、零缺价（缺口由 index_daily 兜底并标 is_stale）",
          not with_outage_missing, str(with_outage_missing[:5]))
    check("东财全挂：连测 10 次无 >2s 尖峰", with_outage_max < 2.0, f"max={with_outage_max:.2f}s")
    print(f"   东财全挂 10 次最大耗时 {with_outage_max:.2f}s")
finally:
    EM.fetch_index_batch = _em_batch_real
    EM.fetch_breadth = _em_breadth_real
    P.EM.fetch_index_batch = _em_batch_real
    P.EM.fetch_breadth = _em_breadth_real
    breaker.record_success(P.EM_QUOTE_HOST)

# ============================================================
# E. 真实链路冒烟
# ============================================================
head("E. 真实链路冒烟（不打桩，看当前环境的真实表现）")

from services.providers.base import cache   # noqa: E402

times = []
last = None
for _ in range(3):
    cache.clear()
    t = time.time()
    last = IDX.index_cards()
    times.append(time.time() - t)

srcs = {}
for it in last["items"]:
    k = it.get("source") or "?"
    srcs[k] = srcs.get(k, 0) + 1
missing = [(x["name"], x.get("price")) for x in last["items"] if x.get("price") in (None, 0)]

check("真实链路：卡片数 = 应为数", len(last["items"]) == expected,
      f"{len(last['items'])} / {expected}")
check("真实链路：零 0 值 / 零缺价", not missing, str(missing[:5]))
check("真实链路：单次 <2s", max(times) < 2.0, f"{max(times):.2f}s")
print(f"   耗时 {[round(x, 2) for x in times]}  来源分布 {srcs}")
print(f"   熔断状态 {breaker.status()}")

# ============================================================
print("\n" + "=" * 72)
if fail:
    print(f"失败 {len(fail)} 项：")
    for f in fail:
        print(f"  ✗ {f}")
    sys.exit(1)
print("全部通过：指数退避、降级链重排、NO_PROXY 直连、限流期首页全量有价 均正常。")
print("=" * 72)
