"""同花顺：热股榜

接口：`dq.10jqka.com.cn` 热股榜（实测 0.3-1.4s 返回，限流宽松）。

market 字段：17=沪 / 33=深。实测该接口**只支持 `stock_type=a`**
（hk/us/bse/bj 全部返回 status_code=-1），港股走独立分支但当前不可用。

P0-5 修复（2026-12-08）：
    旧代码 `mkt = "SH" if 17 else "SZ" if 33 else "HK"` —— 任何未知 market 码都被兜底成
    **HK**，而这些条目是在 `stock_type=a`（A 股榜）里抓的，会被并进 A 股池，
    后续按 hk 前缀取行情 → 取不到或取错（与 P0-2 港股字段错位叠加）。
    现改为：未知 market 码**按代码段推断**（含北交所 BJ），并打 warning 留痕，
    **绝不兜底成 HK**。
"""
from __future__ import annotations

import logging
from typing import List

import config as C
from services.providers.base import http, source_gate
from services.providers.tencent import infer_a_market

log = logging.getLogger("providers.ths")

THS_MKT_SH, THS_MKT_SZ = 17, 33


def map_market(mkt_code, code: str, stock_type: str = "a") -> str:
    """同花顺 market 码 → 内部市场（SH/SZ/BJ/HK）。

    未知码按代码段推断（北交所 43/83/87/88/92 → BJ），**不兜底成 HK**。
    """
    if stock_type == "hk":
        return "HK"
    if mkt_code == THS_MKT_SH:
        return "SH"
    if mkt_code == THS_MKT_SZ:
        return "SZ"
    mkt = infer_a_market(code)
    log.warning("同花顺未知 market 码 %r（code=%s）→ 按代码段推断为 %s（不兜底 HK）",
                mkt_code, code, mkt)
    return mkt


@source_gate("ths", [])
def fetch_hot(stock_type: str = "a", page_size: int = 100) -> List[dict]:
    """同花顺热股榜。stock_type: a（实测仅 a 可用；hk 返回 status_code=-1）"""
    url = (
        "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"
        f"?stock_type={stock_type}&type=hour&list_type=normal"
        f"&page_size={page_size}&page_num=1"
    )
    data = http.get(url)
    out: List[dict] = []
    if not isinstance(data, dict) or data.get("status_code") != 0:
        return out
    for item in (data.get("data") or {}).get("stock_list") or []:
        code = str(item.get("code") or "").zfill(6)
        mkt = map_market(item.get("market"), code, stock_type)
        out.append({
            "code": code,
            "market": mkt,
            "rank": item.get("order"),
            "name": item.get("name"),
            "source": C.SRC_THS,
            "source_detail": "热股榜",
            "tags": (item.get("tag") or {}).get("concept_tag") or [],
            "popularity": item.get("popularity_tag"),
            "heat": item.get("rate"),
        })
    return out
