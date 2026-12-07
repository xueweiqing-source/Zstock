"""数据抓取层 —— **已废弃，保留为兼容垫片**

2.0 已把本文件（757 行，4 个数据源混在一起）拆到 `services/providers/*`：

| 1.x（这里） | 2.0 |
|---|---|
| `_get` / `_post_json` | `services.providers.base.http`（+ 熔断 / TTL 缓存 / singleflight） |
| 东财相关 | `services.providers.eastmoney` |
| 腾讯相关 | `services.providers.tencent`（含 **P0-2 港股 PB 修复**） |
| 同花顺 | `services.providers.ths` |
| — | `services.providers.rss`（新增国外新闻源） |
| `build_stock_pool` / `fetch_market_overview` | `services.providers.pool` |

**新代码请直接 `from services import providers as S`**，不要 import 本模块。
本垫片仅为兼容 `deploy/` 下的旧脚本与历史调用点而保留，M1 完成后删除。

迁移示例：
    # 旧
    import scrapers as S
    S.fetch_market_overview()
    # 新
    from services import providers as S
    S.fetch_market_overview()
"""
from __future__ import annotations

import warnings

from services.providers import *  # noqa: F401,F403
from services.providers import __all__ as _NEW_ALL

warnings.warn(
    "scrapers.py 已废弃，请改用 `from services import providers`（见本文件 docstring）",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = list(_NEW_ALL)
