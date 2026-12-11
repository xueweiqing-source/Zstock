#!/usr/bin/env python3
"""美股快照字段定位：用东财 detail 交叉验证，确认每个位置的真实含义。**只读**

现有 parse_quote 把 US 归到 else（港股布局），已见可疑：
  f[47] 被当股息率（AAPL=8.98，但苹果实际股息率约 0.3%）
  f[58] 被当 PB（AAPL=34.61，需核实）
必须用独立数据源交叉验证，不能靠猜。
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/app")

from services.providers import eastmoney as EM  # noqa: E402
from services.providers import tencent as TC  # noqa: E402
from services.providers.base import http  # noqa: E402

CODES = ["AAPL", "MSFT", "TSLA", "NVDA", "JPM", "QQQ"]


def main():
    print("=" * 90)
    print("[A] 腾讯美股快照 vs 东财 detail 交叉验证")
    print("=" * 90)
    text = http.get("https://qt.gtimg.cn/q=" + ",".join(f"us{c}" for c in CODES))
    lines = [l for l in (text or "").splitlines() if "=" in l]

    for line in lines:
        head, body = line.split("=", 1)
        sym = head.strip().replace("v_", "")
        f = body.strip().strip(";").strip('"').split("~")
        raw_code = f[2]
        base = raw_code.split(".")[0]
        print(f"\n  ===== {sym}  f[2]={raw_code}  字段数={len(f)} =====")

        # 东财权威值：f43现价 f57代码 f58名称 f162PE(动) f167PB f173ROE
        #             f116总市值 f117流通市值 f174/f175 52周高低
        secids = EM._us_secid(raw_code)
        d = {}
        for secid in secids:
            d = EM._detail_get(secid, "f43,f57,f58,f162,f167,f173,f116,f117,f174,f175")
            if d:
                print(f"    东财 secid={secid} 命中")
                break
        if not d:
            print(f"    !! 东财 detail 取不到（候选 {secids}）")
        em_pb = EM.to_float(d.get("f167"))
        em_pe = EM.to_float(d.get("f162"))
        em_mcap = EM.to_float(d.get("f116"))
        em_float = EM.to_float(d.get("f117"))
        em_w52h = EM.to_float(d.get("f174"))
        em_w52l = EM.to_float(d.get("f175"))
        print(f"    东财: PB={em_pb} PE={em_pe} 总市值={em_mcap} 流通={em_float} "
              f"52H={em_w52h} 52L={em_w52l}")

        # 找出与东财 PB 吻合的位置
        def near(a, b, tol=0.02):
            if a is None or b is None or b == 0:
                return False
            return abs(a - b) / abs(b) < tol

        print("    -- 与东财 PB 吻合的字段位置 --")
        hits_pb = [i for i in range(len(f)) if near(EM.to_float(f[i]), em_pb)]
        print(f"       {hits_pb}  值={[f[i] for i in hits_pb]}")
        print("    -- 与东财 PE 吻合的字段位置 --")
        hits_pe = [i for i in range(len(f)) if near(EM.to_float(f[i]), em_pe)]
        print(f"       {hits_pe}  值={[f[i] for i in hits_pe]}")
        print("    -- 与东财 52周高 吻合 --")
        hits_h = [i for i in range(len(f)) if near(EM.to_float(f[i]), em_w52h)]
        print(f"       {hits_h}  值={[f[i] for i in hits_h]}")
        print("    -- 与东财 52周低 吻合 --")
        hits_l = [i for i in range(len(f)) if near(EM.to_float(f[i]), em_w52l)]
        print(f"       {hits_l}  值={[f[i] for i in hits_l]}")
        # 市值：东财单位是元，腾讯可能是亿
        if em_mcap:
            print("    -- 与东财总市值/1e8 吻合（即腾讯单位为亿）--")
            hits_m = [i for i in range(len(f))
                      if near(EM.to_float(f[i]), em_mcap / 1e8, tol=0.03)]
            print(f"       {hits_m}  值={[f[i] for i in hits_m]}")
        print(f"    -- 关键位置原值 --")
        for i in (35, 39, 41, 43, 44, 45, 46, 47, 48, 49, 51, 52, 53, 54, 55, 56, 57, 58):
            if i < len(f):
                print(f"       f[{i:>2}]={f[i][:34]}")

    print("\n" + "=" * 90)
    print("[B] fetch_quotes_batch 的 key 问题（美股 code 带交易所后缀）")
    print("=" * 90)
    q = TC.fetch_quotes_batch([("US", c) for c in CODES])
    print(f"  返回 dict 的 key: {list(q.keys())}")
    print(f"  按裸代码取 AAPL: {q.get('AAPL') is not None}")
    print(f"  按 AAPL.OQ 取:   {q.get('AAPL.OQ') is not None}")
    print("  >> 调用方若按裸代码取，美股会全部取不到（真 bug）")

    print("\n" + "=" * 90)
    print("[C] 港股布局对照（确认港股没错位，只有美股需要独立分支）")
    print("=" * 90)
    htext = http.get("https://qt.gtimg.cn/q=hk00700")
    for line in (htext or "").splitlines():
        if "=" not in line:
            continue
        f = line.split("=", 1)[1].strip().strip(";").strip('"').split("~")
        print(f"  hk00700 字段数={len(f)}")
        for i in (35, 39, 44, 45, 46, 47, 48, 49, 58):
            if i < len(f):
                print(f"    f[{i:>2}]={f[i][:34]}")
        hq = TC.parse_quote(line)
        print(f"    parse_quote: pb={hq['pb']} div={hq['dividend_yield']} "
              f"w52H={hq['w52_high']} w52L={hq['w52_low']}")
        hd = EM._detail_get("116.00700", "f167,f174,f175")
        print(f"    东财对照: PB={hd.get('f167')} 52H={hd.get('f174')} 52L={hd.get('f175')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())