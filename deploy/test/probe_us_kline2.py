#!/usr/bin/env python3
"""美股 K 线备选源验证：东财 push2his 走正规 http 通道 + 多 host 重试。**只读**"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, "/app")

from services.providers import eastmoney as EM  # noqa: E402
from services.providers.base import http  # noqa: E402

HOSTS = [
    "https://push2his.eastmoney.com",
    "https://push2his.eastmoney.com",
    "http://push2his.eastmoney.com",
    "https://61.push2his.eastmoney.com",
    "https://push2.eastmoney.com",
]


def try_kline(host, secid, fqt, lmt=300, klt=101):
    url = (f"{host}/api/qt/stock/kline/get"
           f"?secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
           "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
           f"&klt={klt}&fqt={fqt}&beg=0&end=20500101&lmt={lmt}")
    try:
        r = http.get(url)
    except Exception as e:  # noqa: BLE001
        return None, f"异常 {type(e).__name__}: {str(e)[:70]}"
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except Exception:  # noqa: BLE001
            return None, f"非 JSON: {r[:70]}"
    if not isinstance(r, dict):
        return None, f"非 dict {type(r).__name__}"
    d = r.get("data")
    if not d:
        return None, f"data 空 rc={r.get('rc')}"
    kl = d.get("klines") or []
    return (d.get("name"), kl), None


def main():
    print("=" * 78)
    print("[A] 东财 push2his 美股 K 线：host × secid × 复权")
    print("=" * 78)
    ok_combo = None
    for host in dict.fromkeys(HOSTS):
        for secid in ("105.AAPL",):
            for fqt in (1, 2, 0):
                res, err = try_kline(host, secid, fqt)
                tag = f"{host.split('//')[1][:26]:<28} {secid} fqt={fqt}"
                if err:
                    print(f"  {tag} -> {err}")
                    continue
                name, kl = res
                print(f"  {tag} -> {name} {len(kl)} 根")
                if kl:
                    print(f"        首={kl[0]}")
                    print(f"        末={kl[-1]}")
                    if ok_combo is None and len(kl) > 50:
                        ok_combo = (host, fqt)
    if not ok_combo:
        print("\n  !! 东财美股 K 线全部不可用")
    else:
        host, fqt = ok_combo
        print(f"\n  >> 可用组合: {host} fqt={fqt}")
        print("\n" + "=" * 78)
        print("[B] 可用组合下多标的 + 交易所后缀 + ETF 验证")
        print("=" * 78)
        for secid in ("105.AAPL", "105.MSFT", "105.TSLA", "105.NVDA",
                      "106.JPM", "106.BRK_B", "106.BRK.B", "107.SPY", "105.QQQ"):
            for f in (fqt, 0):
                res, err = try_kline(host, secid, f, lmt=300)
                if err:
                    print(f"  {secid:<12} fqt={f} -> {err}")
                    continue
                name, kl = res
                print(f"  {secid:<12} fqt={f} -> {str(name)[:16]:<18} {len(kl)} 根"
                      f"  末={kl[-1][:60] if kl else '—'}")
                break

        print("\n" + "=" * 78)
        print("[C] 周线/月线（klt=102/103）—— 前端 K 线四面板需要")
        print("=" * 78)
        for klt in (101, 102, 103):
            res, err = try_kline(host, "105.AAPL", fqt, lmt=200, klt=klt)
            if err:
                print(f"  klt={klt} -> {err}")
            else:
                name, kl = res
                print(f"  klt={klt} -> {len(kl)} 根  末={kl[-1][:60] if kl else '—'}")

        print("\n" + "=" * 78)
        print("[D] 与腾讯快照现价交叉验证（末根收盘应接近现价）")
        print("=" * 78)
        from services.providers import tencent as TC
        q = TC.fetch_quotes_batch([("US", "AAPL")])
        print(f"  腾讯 usAAPL: {q}")
        res, err = try_kline(host, "105.AAPL", fqt, lmt=5)
        if not err:
            print(f"  东财末根: {res[1][-1] if res[1] else '—'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())