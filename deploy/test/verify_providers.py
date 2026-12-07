#!/usr/bin/env python3
"""provider 抽象验证：P0-2 修复 / 熔断 / TTL 缓存 / singleflight / 降级 / 国外 RSS

用法：
    python deploy/test/verify_providers.py
国外源需代理（容器内或宿主代理），失败仅记录不判失败。
"""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from services import providers as S  # noqa: E402
from services.providers import eastmoney as EM  # noqa: E402
from services.providers import tencent as TC  # noqa: E402
from services.providers.base import breaker, cache, first_ok, to_float  # noqa: E402

fail = []
soft = []


def check(label, cond, extra="", hard=True):
    print(f"   {'✓' if cond else '✗'} {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        (fail if hard else soft).append(label)


print("=" * 72)
print("A. P0-2 修复：港股 PB（腾讯 f[58]，东财 f167 交叉验证）")
print("=" * 72)
q = S.fetch_quotes_batch([("HK", "00700"), ("HK", "00005"), ("SH", "600519")])
check("腾讯批量行情返回 3 只", len(q) == 3, f"实际 {len(q)}: {sorted(q)}")
if "00700" in q:
    pb = q["00700"].get("pb")
    check("港股 00700 PB 有值（旧版恒为 None）", pb is not None, f"pb={pb}")
    check("港股 PB 量级合理 (0.5~10)", pb is not None and 0.5 < pb < 10, f"pb={pb}")
    check("港股 PE 有值", q["00700"].get("pe_ttm") is not None,
          f"pe={q['00700'].get('pe_ttm')}")
if "00005" in q:
    check("港股 00005 PB 有值", q["00005"].get("pb") is not None,
          f"pb={q['00005'].get('pb')}")
if "600519" in q:
    pb = q["600519"].get("pb")
    check("A股 PB 仍取 f[46]（未回归）", pb is not None and 1 < pb < 50, f"pb={pb}")

print("\n" + "=" * 72)
print("B. 腾讯 parse_quote 字段完整性")
print("=" * 72)
if "600519" in q:
    row = q["600519"]
    for k in ("name", "code", "price", "prev_close", "change_pct", "high", "low",
              "pe_ttm", "pb", "mcap_yi", "w52_high", "w52_low"):
        check(f"字段 {k}", k in row, f"={row.get(k)}")

print("\n" + "=" * 72)
print("C. to_float 缺口不估算")
print("=" * 72)
check("'-' → None", to_float("-") is None)
check("'' → None", to_float("") is None)
check("'--' → None", to_float("--") is None)
check("None → None", to_float(None) is None)
check("数字字符串 → float", to_float("12.5") == 12.5)
check("数字 → float", to_float(7) == 7.0)
check("非数字 → None", to_float("TENCENT") is None)

print("\n" + "=" * 72)
print("D. 熔断器逻辑（不依赖外网）")
print("=" * 72)
from services.providers.base import CircuitBreaker  # noqa: E402

cb = CircuitBreaker(fail_threshold=3, cooldown=2, half_open_max=1)
host = "test.example.com"
check("初始放行", cb.allow(host)[0] is True)
cb.record_failure(host)
cb.record_failure(host)
check("2 次失败仍放行", cb.allow(host)[0] is True)
cb.record_failure(host)
allowed, reason = cb.allow(host)
check("3 次失败后熔断打开", allowed is False, f"reason={reason}")
check("熔断期间短路（不重试）", "open" in reason)
cb.record_success(host)
check("成功后恢复", cb.allow(host)[0] is True)
# half_open
cb2 = CircuitBreaker(fail_threshold=1, cooldown=1, half_open_max=1)
cb2.record_failure("h")
check("立即熔断", cb2.allow("h")[0] is False)
time.sleep(1.2)
check("冷却期满进入 half_open 放行", cb2.allow("h")[0] is True)
check("half_open 名额用尽后重新冷却", cb2.allow("h")[0] is False)
cb2.record_success("h")
check("试探成功后恢复", cb2.allow("h")[0] is True)

print("\n" + "=" * 72)
print("E. TTL 缓存 + singleflight")
print("=" * 72)
calls = {"n": 0}
lock = threading.Lock()


def slow_producer():
    with lock:
        calls["n"] += 1
    time.sleep(0.5)
    return {"v": calls["n"]}


cache.clear()
results = []


def worker():
    v, stale = cache.get("k1", 5, slow_producer)
    results.append(v)


threads = [threading.Thread(target=worker) for _ in range(8)]
t0 = time.time()
for t in threads:
    t.start()
for t in threads:
    t.join()
elapsed = time.time() - t0
check(f"8 并发只执行 1 次 producer（singleflight）", calls["n"] == 1,
      f"实际 {calls['n']} 次，耗时 {elapsed:.2f}s")
check("所有线程拿到同一结果", all(r == results[0] for r in results))

# TTL 内不再调用
calls["n"] = 0
v, stale = cache.get("k1", 5, slow_producer)
check("TTL 内命中缓存不调用 producer", calls["n"] == 0 and stale is False)

# TTL 过期后刷新
calls["n"] = 0
v, stale = cache.get("k1", 0.01, slow_producer)
time.sleep(0.05)
v, stale = cache.get("k1", 0.01, slow_producer)
check("TTL 过期后重新拉取", calls["n"] >= 1, f"调用 {calls['n']} 次")

# 刷新失败降级返回旧值
def failing():
    return None


v, stale = cache.get("k1", 0.001, failing)
time.sleep(0.01)
v, stale = cache.get("k1", 0.001, failing)
check("刷新失败降级返回旧值 + is_stale", v is not None and stale is True,
      f"v={v} stale={stale}")

print("\n" + "=" * 72)
print("F. 降级链 first_ok")
print("=" * 72)


def bad():
    return None


def boom():
    raise RuntimeError("炸了")


def good():
    return {"ok": 1}


v, src = first_ok(bad, boom, good)
check("跳过 None 与异常，取到有效值", v == {"ok": 1}, f"src={src}")
v, src = first_ok(bad, boom)
check("全部失败返回 (None, 'none')", v is None and src == "none", f"src={src}")

print("\n" + "=" * 72)
print("G. 同花顺 / 东财（可能被限流，软失败）")
print("=" * 72)
ths = S.fetch_ths_hot("a", 10)
check("同花顺热股榜", len(ths) > 0, f"{len(ths)} 条", hard=False)
if ths:
    check("同花顺条含 market/code/rank", all("market" in x and "code" in x for x in ths))

em = S.fetch_em_popularity("", 10)
check("东财人气榜", len(em) > 0, f"{len(em)} 条（被限流则为空）", hard=False)

st = breaker.status()
print(f"   熔断状态: {st}")

print("\n" + "=" * 72)
print("H. 市场概览（缓存 + 降级）")
print("=" * 72)
cache.clear()
t0 = time.time()
ov = S.fetch_market_overview()
t1 = time.time()
ov2 = S.fetch_market_overview()
t2 = time.time()
a_n = len((ov.get("a_shares") or {}).get("indices") or [])
hk_n = len((ov.get("hk") or {}).get("indices") or [])
g = ov.get("global") or {}
g_n = sum(len(g.get(k) or []) for k in ("us", "asia", "europe"))
check("市场概览有数据", a_n + hk_n + g_n > 0,
      f"A股{a_n} 港股{hk_n} 全球{g_n}", hard=False)
check("二次调用走缓存（明显更快）", (t2 - t1) < (t1 - t0) * 0.5 or (t2 - t1) < 0.05,
      f"首次 {t1 - t0:.2f}s → 二次 {t2 - t1:.4f}s")

print("\n" + "=" * 72)
print("I. 国外新闻 RSS（源级隔离）")
print("=" * 72)
res = S.fetch_foreign_news(per_source=5, total=10)
items = res.get("items") or []
failed_src = res.get("failed_sources") or []
check("国外源有返回", len(items) > 0, f"{len(items)} 条，失败源 {failed_src}", hard=False)
if items:
    check("条目含 region=foreign", all(x.get("region") == "foreign" for x in items))
    check("条目含 title/url/source", all(x.get("title") and x.get("url") for x in items))
    check("Reuters 已从源列表移除",
          not any("Reuters" in (x.get("source") or "") for x in items))
print(f"   源级隔离：失败源 {failed_src or '无'}（单源失败不影响其他源）")

print("\n" + "=" * 72)
print("J. 兼容垫片 scrapers.py")
print("=" * 72)
import warnings  # noqa: E402
with warnings.catch_warnings(record=True) as w:
    warnings.simplefilter("always")
    import scrapers as OLD
    got_warn = any(issubclass(x.category, DeprecationWarning) for x in w)
check("导入触发 DeprecationWarning", got_warn)
check("垫片导出 fetch_market_overview", hasattr(OLD, "fetch_market_overview"))
check("垫片导出 build_stock_pool", hasattr(OLD, "build_stock_pool"))
check("垫片导出 fetch_kline", hasattr(OLD, "fetch_kline"))
check("垫片导出 fetch_quotes_batch", hasattr(OLD, "fetch_quotes_batch"))

print("\n" + "=" * 72)
if fail:
    print(f"硬失败 {len(fail)} 项：")
    for f in fail:
        print(f"   ✗ {f}")
    sys.exit(1)
if soft:
    print(f"软失败 {len(soft)} 项（外网/限流相关，不阻断）：")
    for f in soft:
        print(f"   ~ {f}")
print("全部硬性检查通过。")
print("=" * 72)
