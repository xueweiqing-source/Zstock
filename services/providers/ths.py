"""同花顺：热股榜

接口：`dq.10jqka.com.cn` 热股榜（实测 0.3-1.4s 返回，限流宽松）。

注意：同花顺 market 字段 17=沪 / 33=深，港股走 `stock_type=hk` 独立分支。
"""
from __future__ import annotations

import logging
from typing import List

import config as C
from services.providers.base import http

log = logging.getLogger("providers.ths")


def fetch_hot(stock_type: str = "a", page_size: int = 100) -> List[dict]:
    """同花顺热股榜。stock_type: a / hk(可能不可用)"""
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
        mkt_code = item.get("market")
        # 同花顺 market: 17=沪, 33=深；港股另行处理
        mkt = "SH" if mkt_code == 17 else "SZ" if mkt_code == 33 else "HK"
        if stock_type == "hk":
            mkt = "HK"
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
