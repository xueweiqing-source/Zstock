#!/usr/bin/env python3
"""美股 K 线深度探测：为什么只回 2 根？换参数/换接口找可用通道。**只读**"""
from __future__ import annotations

import sys

sys.path.insert(0, "/app")

from services.providers import tencent as TC  # noqa: E402
from services.providers.base import http  # noqa: E402


def show(tag, data, sym="usAAPL"):
    if not isinstance(data, dict):
        print(f"  {tag}: 非 dict {type(data).__name__} -> {str(data)[:120]}")
        return
    node = (data.get("data") or {}).get(sym)
    if not isinstance(node, dict):
        print(f"  {tag}: node 缺失/非dict，data键={list((data.get('data') or {}).keys())[:5]}")
        return
    parts = []
    for k, v in node.items():
        if isinstance(v, list):
            parts.append(f"{k}={len(v)}根")
    print(f"  {tag}: {', '.join(parts) if parts else list(node.keys())}")
    for k, v in node.items():
        if isinstance(v, list) and v and isinstance(v[0], list):
            print(f"      {k} 首={v[0][:6]}")
            print(f"      {k} 末={v[-1][:6]}")


def main():
    sym = "usAAPL"
    print("=" * 74)
    print("[A] fqkline 参数变体（param=sym,day,start,end,count,fq）")
    print("=" * 74)
    variants = [
        ("空start/end + 30 + qfq", f"param={sym},day,,,30,qfq"),
        ("空start/end + 300 + qfq", f"param={sym},day,,,300,qfq"),
        ("空start/end + 30 无fq", f"param={sym},day,,,30"),
        ("显式区间 + 300 + qfq", f"param={sym},day,2025-01-01,2026-12-10,300,qfq"),
        ("显式区间 + 300 无fq", f"param={sym},day,2025-01-01,2026-12-10,300"),
        ("只给end + 300", f"param={sym},day,,2026-12-10,300"),
        ("6参数补空fq", f"param={sym},day,,,300,"),
    ]
    for tag, p in variants:
        try:
            show(tag, TC._kline_get("/appstock/app/fqkline/get", p))
        except Exception as e:  # noqa: BLE001
            print(f"  {tag}: 异常 {e}")

    print("\n" + "=" * 74)
    print("[B] usfqkline 专用接口参数变体")
    print("=" * 74)
    for tag, p in variants:
        try:
            show(tag, TC._kline_get("/appstock/app/usfqkline/get", p))
        except Exception as e:  # noqa: BLE001
            print(f"  {tag}: 异常 {e}")

    print("\n" + "=" * 74)
    print("[C] 其他候选接口")
    print("=" * 74)
    paths = [
        "/appstock/app/uskline/get",
        "/appstock/app/kline/mkline",
        "/appstock/app/newfqkline/get",
        "/appstock/app/day/query",
    ]
    for path in paths:
        for p in (f"param={sym},day,,,300,qfq", f"param={sym},day,,,300"):
            try:
                show(f"{path} [{p[-12:]}]", TC._kline_get(path, p))
            except Exception as e:  # noqa: BLE001
                print(f"  {path}: 异常 {str(e)[:80]}")

    print("\n" + "=" * 74)
    print("[D] 港股对照（同参数 hk00700 应回满）—— 确认不是参数写错")
    print("=" * 74)
    show("hk00700 hkfqkline 300 qfq",
         TC._kline_get("/appstock/app/hkfqkline/get",
                       "param=hk00700,day,,,300,qfq"), sym="hk00700")
    show("sh600519 fqkline 300 qfq",
         TC._kline_get("/appstock/app/fqkline/get",
                       "param=sh600519,day,,,300,qfq"), sym="sh600519")

    print("\n" + "=" * 74)
    print("[E] 东财美股 K 线（备选源）")
    print("=" * 74)
    # 东财 secid：105.AAPL / 106.BRK_B / 107.SPY
    for secid in ("105.AAPL", "105.TSLA", "107.QQQ"):
        url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
               f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
               "&fields2=f51,f52,f53,f54,f55,f56,f57,f58"
               "&klt=101&fqt=1&beg=20250101&end=20261210&lmt=300")
        try:
            r = http.get(url)
            import json
            d = json.loads(r) if isinstance(r, str) else r
            data = (d or {}).get("data")
            if not data:
                print(f"  {secid}: data 为空（rc={(d or {}).get('rc')}）")
                continue
            kl = data.get("klines") or []
            print(f"  {secid}: {data.get('name')} klines={len(kl)} 根")
            if kl:
                print(f"      首={kl[0]}")
                print(f"      末={kl[-1]}")
        except Exception as e:  # noqa: BLE001
            print(f"  {secid}: 异常 {str(e)[:100]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())