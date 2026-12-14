"""大师持仓数据：随镜像发布的静态快照（13F 季报 + 公开重仓整理）

刷新方式：更新 `masters_data/*.json` 后重新构建镜像。数据口径与「大师持仓」研究稿一致：
- 13F：SEC EDGAR 季报股数 × 最新收盘价；成本为首次披露季收盘价的估算值
- 林园：A 股公开重仓，无 13F，市值为披露股数 × 现价或媒体口径
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DIR = Path(__file__).with_name("masters_data")

# 展示顺序：巴菲特固定第一，腾讯未接入
ORDER = ("berkshire", "duan", "li", "lin")


@lru_cache(maxsize=None)
def load(key: str) -> dict | None:
    if key not in ORDER:
        return None
    fn = _DIR / (key + ".json")
    if not fn.exists():
        return None
    return json.loads(fn.read_text(encoding="utf-8"))


def summary_list() -> list[dict]:
    out = []
    for key in ORDER:
        d = load(key)
        if not d:
            continue
        out.append({
            "key": d["key"], "name": d["name"], "vehicle": d.get("vehicle"),
            "mode": d.get("mode"), "ccy": d.get("ccy"), "asof": d.get("asof"),
            "quote_date": d.get("quote_date"), "n_pos": len(d.get("items") or []),
            "total": d.get("total"),
        })
    return out
