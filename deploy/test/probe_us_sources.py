#!/usr/bin/env python3
"""美股数据源实测探针（PRD §6.3.3 / §14 Q10）—— **只读，不写库**

回答三个「待验证」：
  1. 东财 clist（m:105/106/107）全量列表 + 成交额榜 是否可用
  2. 腾讯 us 前缀快照字段布局 —— 现有 parse_quote 把 US 归到 else 分支
     （= 港股布局），必须逐字段核对是否错位
  3. 腾讯 us K 线（fqkline / kline 通道）是否可用、复权口径如何

用法：
    docker compose exec -T web python deploy/test/probe_us_sources.py
"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, "/app")

import config as C  # noqa: E402
from services.providers import eastmoney as EM  # noqa: E402
from services.providers import tencent as TC  # noqa: E402
from services.providers.base import http  # noqa: E402

# 覆盖三大交易所 + 不同价格量级 + 一只 ETF（QQQ）做对照
SAMPLES = [
    ("AAPL", "苹果", "NASDAQ/105"),
    ("MSFT", "微软", "NASDAQ/105"),
    ("TSLA", "特斯拉", "NASDAQ/105"),
    ("BRK.B", "伯克希尔B", "NYSE/106 含点号"),
    ("JPM", "摩根大通", "NYSE/106"),
    ("QQQ", "纳指ETF", "NASDAQ/105 ETF"),
]


def hr(t):
    print("\n" + "=" * 74)
    print(t)
    print("=" * 74)


def probe_list():
    hr("[1] 东财 clist 全量列表（m:105/106/107）")
    print(f"  FS 配置: {EM.STOCK_LIST_FS.get('US')}")
    rows, total = EM.fetch_stock_list("US", page=1, page_size=100)
    print(f"  首页返回 {len(rows)} 条，total={total}")
    if not rows:
        print("  !! 列表不可用")
        return False
    for r in rows[:8]:
        print(f"    {r['code']:<10} {r['market']:<4} {r['name'][:20]:<22} "
              f"price={r.get('price')} list_date={r.get('list_date')}")
    # 翻页稳定性：第 2 页与第 1 页不应重叠
    rows2, _ = EM.fetch_stock_list("US", page=2, page_size=100)
    s1 = {r["code"] for r in rows}
    s2 = {r["code"] for r in rows2}
    print(f"  第2页 {len(rows2)} 条，与首页重叠 {len(s1 & s2)} 只（应为 0）")
    # pz 上限
    rows_big, _ = EM.fetch_stock_list("US", page=1, page_size=500)
    print(f"  pz=500 实际返回 {len(rows_big)} 条（东财上限实测）")
    return True


def probe_hot():
    hr("[2] 美股热度代理：成交额榜")
    # 东财 clist 按成交额 f6 降序
    q = ("?pn=1&pz=30&po=1&np=1&fltt=2&invt=2&fid=f6"
         f"&fs={EM.STOCK_LIST_FS['US']}&fields=f12,f13,f14,f2,f3,f6,f5")
    try:
        data, delayed = EM._fetch_clist(q)
    except Exception as e:  # noqa: BLE001
        print(f"  !! 异常 {e}")
        return False
    if not data:
        print("  !! 成交额榜不可用（空响应）")
        return False
    diff = data.get("diff") or []
    print(f"  返回 {len(diff)} 条，delayed={delayed}，total={data.get('total')}")
    for it in diff[:10]:
        amt = it.get("f6")
        amt_yi = round(amt / 1e8, 2) if isinstance(amt, (int, float)) else None
        print(f"    {it.get('f12'):<10} m={it.get('f13')} {str(it.get('f14'))[:18]:<20} "
              f"价={it.get('f2')} 涨幅={it.get('f3')}% 成交额={amt_yi}亿")
    return True


def probe_quote():
    hr("[3] 腾讯 us 快照 —— 逐字段核对（现有代码把 US 当港股布局！）")
    syms = ",".join(f"us{c}" for c, _, _ in SAMPLES)
    text = http.get(f"https://qt.gtimg.cn/q={syms}")
    if not isinstance(text, str) or "=" not in text:
        print("  !! 快照不可用")
        return False
    lines = [l for l in text.splitlines() if "=" in l]
    print(f"  返回 {len(lines)} 行")
    for line in lines:
        head, body = line.split("=", 1)
        f = body.strip().strip(";").strip('"').split("~")
        sym = head.strip().replace("v_", "")
        print(f"\n  --- {sym}  字段总数={len(f)} ---")
        # 打印前 60 个字段，人工比对
        for i in range(0, min(62, len(f))):
            v = f[i]
            if v == "":
                continue
            print(f"    f[{i:>2}] = {v[:40]}")
        q = TC.parse_quote(line)
        if q:
            print(f"    >> parse_quote: market={q['market']} price={q['price']} "
                  f"prev={q['prev_close']} chg%={q['change_pct']} "
                  f"pe={q['pe_ttm']} pb={q['pb']}")
            print(f"       mcap_yi={q['mcap_yi']} mcap_float={q['mcap_float_yi']} "
                  f"w52H={q['w52_high']} w52L={q['w52_low']} div={q['dividend_yield']}")
            print(f"       quote_time={q['quote_time']}")
    return True


def probe_kline():
    hr("[4] 腾讯 us K 线通道")
    for code in ("AAPL", "TSLA", "QQQ"):
        print(f"\n  --- us{code} ---")
        for fq in ("qfq", "hfq", ""):
            try:
                r = TC.fetch_kline_ex("US", code, days=30, fq=fq)
                rows = r["rows"]
                print(f"    请求 fq={fq or '(不复权)':<10} 实际 fq={r['fq'] or '(不复权)':<10} "
                      f"根数={len(rows)}")
                if rows:
                    print(f"      首 {rows[0]['date']} O={rows[0]['open']} C={rows[0]['close']}"
                          f"  末 {rows[-1]['date']} O={rows[-1]['open']} C={rows[-1]['close']}")
            except Exception as e:  # noqa: BLE001
                print(f"    请求 fq={fq} 异常: {e}")
        # 原始通道对照
        raw = TC._fetch_plain_kline("US", code, 10)
        print(f"    plain kline 通道: {len(raw)} 根")
    return True


def probe_raw_kline_shape():
    hr("[5] 腾讯 us K 线原始响应结构（看有无 qfqday/hfqday 键）")
    for path in ("/appstock/app/fqkline/get", "/appstock/app/usfqkline/get",
                 "/appstock/app/kline/kline"):
        sym = "usAAPL"
        param = (f"param={sym},day,,,30,qfq" if "fqkline" in path
                 else f"param={sym},day,,,30")
        try:
            data = TC._kline_get(path, param)
        except Exception as e:  # noqa: BLE001
            print(f"  {path}: 异常 {e}")
            continue
        if not isinstance(data, dict):
            print(f"  {path}: 非 dict（{type(data).__name__}）")
            continue
        node = (data.get("data") or {}).get(sym)
        if node is None:
            print(f"  {path}: data.{sym} 缺失，顶层键={list(data.keys())} "
                  f"data键={list((data.get('data') or {}).keys())[:6]}")
            continue
        keys = list(node.keys()) if isinstance(node, dict) else type(node).__name__
        print(f"  {path}: node 键={keys}")
        if isinstance(node, dict):
            for k in keys:
                v = node[k]
                if isinstance(v, list) and v and isinstance(v[0], list):
                    print(f"      {k}: {len(v)} 根，样本={v[-1]}")
    return True


def main():
    print(f"美股数据源实测（只读探针）  KLINE_DAYS={C.KLINE_DAYS}")
    results = {}
    for name, fn in (("list", probe_list), ("hot", probe_hot),
                     ("quote", probe_quote), ("kline", probe_kline),
                     ("kline_shape", probe_raw_kline_shape)):
        try:
            results[name] = fn()
        except Exception as e:  # noqa: BLE001
            print(f"  !! {name} 整体异常: {type(e).__name__}: {e}")
            results[name] = False
    hr("探测汇总")
    for k, v in results.items():
        print(f"  {k:<14} {'有响应' if v else '无响应/异常'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())