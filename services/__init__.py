"""服务层（services）

2.0 把原 `scrapers.py`（757 行，4 个数据源混在一起）拆成：
- `providers/base.py`       HTTP 客户端 / 熔断 / TTL 缓存 / singleflight / 降级链
- `providers/eastmoney.py`  东财（人气榜 / 港股榜 / F10 财务 / 7x24 快讯 / 指数）
- `providers/tencent.py`    腾讯（批量行情 / K 线 / 指数兜底）
- `providers/ths.py`        同花顺热股榜
- `providers/rss.py`        国外财经新闻 RSS
- `providers/pool.py`       跨源合并（build_stock_pool）

上层服务（消费 provider，不含抓取细节）：
- `session.py`              市场交易时段状态机（10 市场 / 跨时区 / 日历降级）
- `indices.py`              首页指数栏（指数快照 × 时段状态 → 卡片字段）
- `news.py`                 首页消息栏（国内/国外拉取、归一化、去重、TOP10、落库）
- `klines.py`               K 线周期聚合（日 → 周 / 月）

对外仍通过 `services.providers` 汇总导出，函数签名与 1.x 保持兼容。
"""
