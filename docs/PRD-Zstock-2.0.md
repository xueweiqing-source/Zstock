# Zstock 2.0 产品需求文档（PRD）

| 项 | 内容 |
|---|---|
| 版本 | v2.0-draft1 |
| 日期 | 2026-12-07 |
| 状态 | 待评审（14 项待确认见 §14） |
| 前置 | 已完成 1.x 全量代码走读（6852 行，34 项问题清单） |

---

## 1. 背景与目标

### 1.1 现状

Zstock 1.x 是「每日一期预测报告」系统：22:00 定时跑 pipeline（热股池 → 行情 → K线/财务 → 消息面 → 大盘预测 → 回测对账 → HTML 报告），Web 端 4 个页面（仪表盘 / 报告中心 / 回测与准确率 / 规则与研判）。

### 1.2 现状问题（走读结论摘要）

| 类别 | 问题 | 对产品的直接影响 |
|---|---|---|
| 定位 | 只有"报告"，没有"盯盘" | 每天只在 22:00 有信息，交易时段内无法使用 |
| 数据 | 无实时行情、无自选、无多市场 | 只能看 TOP100 热股，无法跟踪自己的持仓/关注标的 |
| 回测 | 结果只在内存缓存（5min），不落库 | 无法回溯、无法横向对比，改参数就丢结果 |
| 架构 | 单文件 webapp.py（525 行）+ 单文件 main.js（1371 行） | 新增 5 个板块后必然失控 |
| 数据可信度 | 9 项 P0（含周末跑出僵尸预测、港股 PB 恒空、命中率被污染） | 现有回测/命中统计不可直接作为决策依据 |

### 1.3 改造目标

从「预测报告系统」升级为「个人投研工作台」：**实时行情 + 自选管理 + 多市场股票池 + 预测 + 报告 + 可复现回测 + 集中配置**。

### 1.4 成功指标（本期）

| 指标 | 目标 |
|---|---|
| 首页首屏（指数+新闻+预测首屏） | P95 < 2s，三个区块互不阻塞 |
| 自选池刷新 | 交易时段 5s 生效，非交易时段自动降频；单次刷新后端外网调用 ≤ 批量数/50 |
| 股票池搜索 | 本地库检索 P95 < 300ms（不实时打外网） |
| 回测 | 结果 100% 持久化可回溯；同一参数重跑结果一致；支持 ≥5 组横向对比 |
| 数据正确性 | P0-1/P0-2/P0-3/P0-4/P0-5 全部修复并有回归验证 |

---

## 2. 范围

### 2.1 本期 In

1. 信息架构重构（5 大板块 + 默认落地首页）
2. 首页：指数栏、消息栏（国内外 TAB）、预测栏（分页 + 同花顺风格 K 线）
3. 股票池：自选池 / 股票池（多市场 + 实时搜索）/ 自定义分组
4. 报告池：迁移现有报告能力（逻辑不变）
5. 回测管理：指标管理 + 回测管理（异步 + 持久化 + 横向对比）
6. 配置管理：模型配置 + 系统配置
7. 数据层新增：自选、分组、股票主数据、指数快照、回测任务与结果、任务日志
8. 修复走读发现的 P0 数据可信问题（数据源相关部分）

### 2.2 本期 Out

- 多用户体系（已确认单用户，自选/分组全局一份）
- 券商 OpenAPI 接入（已确认走公开接口；provider 抽象预留）
- 交易/下单能力（明确不做）
- 报告池内容优化（用户后续提出）
- 工程化（单测/CI/前端组件化拆分）——用户明确暂缓，但 §12 保留最小必要项
- KOSPI **个股**全量（公开源不可靠，见 §11）

---

## 3. 已确认决策与关键假设

### 3.1 已确认（用户决策）

| # | 决策 | 影响 |
|---|---|---|
| D1 | 数据源：全走公开接口（东财/腾讯/新浪/RSS），无券商账户 | 不引入 OpenD；provider 层抽象，预留 OpenAPI 插槽 |
| D2 | 单用户，沿用现有 admin 口令 | 自选/分组/回测记录不带 user_id |
| D3 | 沿用 Flask + Vue3 + antd + esbuild 单仓增量演进 | 复用 analysis/backtest/report_gen 全部逻辑 |
| D4 | 本地 Docker 部署 | compose 拆 `web` / `worker` / `mysql` 三服务（见 §9.1） |
| D5 | 43 项预测规则阈值归入「回测管理 → 指标管理」 | 指标管理页含「技术指标」+「分析规则」两组 |
| D6 | 预测命中率对账归入「回测管理 → 回测管理」 | 作为页签，与回测结果同域 |
| D7 | KOSPI 仅做指数，个股支持手动添加 | 个股全量列二期（公开源不可靠） |
| D8 | 自选个股**允许属于多个分组** | 数据模型改为多对多（`watchlist` + `watchlist_groups`），见 §6.2.2 / §10.1 |
| D9 | 容器走宿主机 FlClash 代理（HTTP_PROXY 方式） | 宿主机实测配置与落地方案见 §11.2 |
| D10 | **改为独立 mihomo 代理容器**（替代 D9） | 用户不希望宿主机常驻 FlClash；已实测打通，见 §11.2.8。FlClash 客户端可完全关闭 |

### 3.2 关键假设（未确认，按此推进，见 §14）

| # | 假设 | 备选 |
|---|---|---|
| A3 | 指数栏「前 1 交易日开/收」= 休市时取最近交易日日线（需指数日线落库） | 只显示收盘价，不显示开盘 |
| A4 | 消息 TOP10 排序 = 时间倒序取最新 10 条（热度无公开数据） | 关键词权重排序 |
| A5 | 预测栏分页 = 服务端分页（每页 20/50），非按期分页 | — |
| A6 | 自选池字段集 = 同花顺/东财常用列（§6.2.1），支持列显示自定义（二期） | 固定列 |
| A7 | 回测只做多、不做空（沿用现有引擎口径） | — |

---

## 4. 信息架构与导航

### 4.1 导航结构

```
首页（默认落地，#/home；无路径 / 空 hash 均落首页）
├─ 指数栏（全球重点指数卡片）
├─ 消息栏（Tab：国内 | 国外）
└─ 预测栏（筛选 + 分页表格 + K 线抽屉）

股票池（#/pool）
├─ Tab 自选池
├─ Tab 股票池（内含市场 Tab：A股 | 港股 | 美股 | KOSPI）
└─ Tab 自定义分组

报告池（#/reports）        ← 迁移现有报告中心，逻辑不变

回测管理（#/backtest）
├─ 子菜单 指标管理（#/backtest/indicators）
└─ 子菜单 回测管理（#/backtest/runs）

配置管理（#/settings）
├─ 模型配置
├─ 系统配置
└─ 任务状态
```

### 4.2 路由与默认落地

| 路由 | 页面 | 说明 |
|---|---|---|
| `/`（无 hash） | 首页 | 前端 `location.hash` 为空时默认 `#/home`；后端 catch-all 保持返回 SPA |
| `#/home` | 首页 | 替代原 `#/dashboard` |
| `#/pool` | 股票池 | Tab 状态用 query/hash 参数保持可分享（如 `#/pool?tab=watch`） |
| `#/reports`、`#/reports/<run_id>` | 报告池 / 报告详情 | `/api/runs`（含按期命中率）+ `/api/report/<run_id>`；`#/runs`、`#/report/<id>` 保留兼容别名 |
| `#/backtest/indicators` | 指标管理 | 原「规则与研判」的规则部分迁入 |
| `#/backtest/runs` | 回测管理 | 原「回测与准确率」升级 |
| `#/settings` | 配置管理 | 原 LLM 配置迁入 |
| `#/stock/<market>/<code>` | 个股详情（K 线四面板） | 保留，首页/自选/预测均可跳转 |

**验收**：直接访问 `http://host:8501/`（不带任何路径）必须落在首页，且不出现 404 或登录后跳回仪表盘。

**状态：首页路由已实现（2026-12-08）** —— `#/home` 为默认落地，`#/dashboard` 保留为兼容别名；
`#/pool`（M2）、`#/backtest/indicators|runs`（M3）、`#/settings` 子项（M4）随各里程碑落地，
当前侧栏仍为「首页 / 报告中心 / 回测与准确率 / 规则与研判」，不做超前改名以免给出不存在的能力。

**状态：报告池路由已实现（2026-12-10）** —— `#/reports` / `#/reports/<run_id>` 上线，
`#/runs` / `#/report/<id>` 保留兼容别名，与首页预测栏双向期号联动（详见 §7）。

**状态：规则与研判页签化已实现（2026-12-29）** —— `#/settings` 按能力拆为 3 个页签：
规则与研判（`#/settings`，默认）/ LLM 研判配置（`#/settings/llm`）/ 系统配置（`#/settings/system`），
页签样式对齐回测页，状态写入 hash；`#/settings/tasks` 仍为独立任务状态页。
细则见 `docs/PRD-规则与研判Tab拆分.md`，原型 `docs/prototype/settings-tabs.html`。

### 4.3 现有页面迁移映射

| 1.x | 2.0 | 处理 |
|---|---|---|
| 仪表盘 | 首页 | 拆为指数栏/消息栏/预测栏；原"方向分布/置信度分布/大盘判断"卡片合并进预测栏顶部概览 |
| 报告中心 | 报告池 | 逻辑原样迁移；补样本数/命中率/大盘判断列 + 期号联动（§7，已完成） |
| 回测与准确率 | 回测管理（回测管理 + 预测对账） | 命中率对账保留为页签；新增持久化与横向对比 |
| 规则与研判 | 指标管理（规则部分）+ 配置管理（模型部分） | 拆分 |
| 个股工作台 | 保留 | K 线组件升级为同花顺风格后复用 |

---

## 5. 首页

### 5.1 指数栏

#### 5.1.1 需求

- 展示全球重点市场指数卡片（建议 12-16 个，按区域分组：A股 / 港股 / 美股 / 亚太 / 欧洲）
- 每张卡片必须标明：**市场状态**（交易中 / 已收盘 / 休市）、**开盘价**、**收盘价或最新价**、**涨跌额**、**涨跌幅**
- 配色遵循 A 股惯例：**涨红跌绿**（涨 `#cf1322`，跌 `#389e0d`，平 `#8c8c8c`）
- 交易时段内自动刷新（默认 10s），休市后停止刷新并显示"最后更新"

#### 5.1.2 卡片字段

| 字段 | 说明 | 交易中 | 已收盘/休市 |
|---|---|---|---|
| 名称 + 代码 | 如 上证指数 000001.SH | ✓ | ✓ |
| 市场状态标签 | 交易中(绿点) / 已收盘(灰) / 休市(灰) | ✓ | ✓ |
| 主价格 | 现价 | 最新价 | 最近交易日收盘价 |
| 涨跌额 / 涨跌幅 | 相对昨收 | ✓ | ✓ |
| 今开 | 当日开盘价 | ✓ | 最近交易日开盘价 |
| 昨收 | 前一交易日收盘 | ✓ | ✓ |
| 成交额（可选） | A 股两市合计 | ✓ | ✓ |
| 更新时点 | 数据时间（市场本地时间 + 北京时间） | ✓ | ✓ |

#### 5.1.3 关键设计：市场交易时段状态机

跨时区市场必须按**市场本地时区**判断状态，不能用服务器时间一刀切。

**状态：已实现（2026-12-07，`services/session.py`）**

```
market_session(market, now=None) -> {
    market, label, tz,
    status: TRADING|CLOSED|HOLIDAY,        # 对外主状态
    phase:  PRE_OPEN|MORNING|BREAK|AFTERNOON|AFTER_CLOSE|WEEKEND|HOLIDAY,  # 细分阶段
    is_trading, local_now, local_now_bj, weekday,
    last_trading_day, next_open, next_open_bj, sessions,
    calendar_verified, calendar_source     # db | weekday_fallback
}
any_trading(keys)      -> 任一市场交易中（自选跨市场时决定是否高频）
quote_ttl(keys)        -> 交易中 3s / 休市 30s（已接入 fetch_market_overview 的 TTL）
sessions_snapshot(keys)-> GET /api/market/sessions 的返回体
```

| 市场 | 键 | 时区 | 交易时段（本地） | 数据源 |
|---|---|---|---|---|
| A股（SH/SZ） | `A` | Asia/Shanghai | 09:30-11:30, 13:00-15:00 | 东财 ulist + 腾讯兜底 |
| 港股 | `HK` | Asia/Hong_Kong | 09:30-12:00, 13:00-16:00 | 东财 + 腾讯 |
| 美股 | `US` | America/New_York | 09:30-16:00 | 东财 100.DJIA/SPX/NDX |
| 韩国 | `KR` | Asia/Seoul | 09:00-15:30 | 东财 100.KS11 |
| 日本 | `JP` | Asia/Tokyo | 09:00-11:30, 12:30-15:30 | 东财 100.N225 |
| 新加坡 | `SG` | Asia/Singapore | 09:00-12:00, 13:00-17:00 | 东财 100.STI |
| 印度 | `IN` | Asia/Kolkata | 09:15-15:30 | 东财 100.SENSEX |
| 英国 | `UK` | Europe/London | 08:00-16:30 | 东财 100.FTSE |
| 德国 | `DE` | Europe/Berlin | 09:00-17:30 | 东财 100.GDAXI |
| 法国 | `FR` | Europe/Paris | 09:00-17:30 | 东财 100.FCHI |

时段上界为**开区间**：`11:30` 整点即已休市（`BREAK`），`15:00` 整点即已收盘（`AFTER_CLOSE`）。

别名与区域键：`SH/SZ/BJ/CN/a_shares → A`；区域键 `a_shares / hk / us / asia / europe`
由 `expand_markets()` 展开为市场列表（与 `pool.MARKET_SECS` 分组名对齐）。

节假日：查 `market_calendar(market, date, is_trading_day)`。
**查不到记录时按"工作日=开市"降级，并置 `calendar_verified=false`**
（前端必须提示"节假日未校验"，绝不假装已校验）；DB 不可用时同样降级 ——
状态机不能因为查不到日历而整体失效。日历查询结果 TTL 缓存 5 分钟，
**DB 异常不写缓存**（否则 DB 恢复后还要等 5 分钟）；写入日历后需调 `clear_calendar_cache()`。

时区实现：`zoneinfo` + `tzdata`。Windows 与 slim 镜像不带 IANA 时区库，
**必须 `pip install tzdata`**（已列入 `requirements.txt`），否则 `ZoneInfoNotFoundError`。

实测（`deploy/test/verify_session.py`，全部通过）：A股/港股时段边界 16 项、
美股跨时区与夏令时（冬令时差 13h / 夏令时差 12h）、周末 last/next 交易日、
日历降级与校验标记、`prev|next_trading_day` DAO（含跨周末、无数据返回 None 不兜底）、
`any_trading`/`quote_ttl`、区域展开、`/api/market/sessions` 端点（匿名 401 / 区域展开 7 市场 / 未知市场不 500）。

#### 5.1.4 接口

**状态：已实现（2026-12-08，`services/indices.py` + `app/blueprints/home.py`）**
**验收：`deploy/test/verify_home_m1.py` A 段（字段完整性 / 区域过滤与别名 / refresh_interval 联动）**

`GET /api/market/indices?regions=a,hk,us,asia,europe`

- 返回每指数：`{name, code, market, status, price, open, prev_close, change, change_pct, amount, quote_time_local, quote_time_bj, is_stale}`
- 缓存：进程内 TTL **3s（交易中）/ 30s（休市）**（`config.QUOTE_CACHE_TTL` / `QUOTE_CACHE_TTL_IDLE`，
  由 `services.session.quote_ttl()` 按市场状态自适应）；单飞防击穿（singleflight）
- 降级：东财失败 → 腾讯；全失败 → 返回缓存 + `is_stale=true` + 标注数据时间

### 5.2 消息栏

#### 5.2.1 需求

- 每 5 分钟拉取国内外主流财经新闻渠道
- **TAB 分栏：国内 | 国外**，每栏 TOP10，附原文链接
- 每条显示：标题、来源、发布时间（相对+绝对）、链接（外链新窗口）
- 前端 60s 轮询（或手动刷新按钮），显示"最后拉取时间"与下次拉取倒计时

#### 5.2.2 数据源（待验证可达性，见 §14 Q4）

| 区域 | 渠道 | 备注 |
|---|---|---|
| 国内 | 东方财富 7x24 快讯（现有 `fetch_news`） | 已验证可用 |
| 国内 | 财联社电报 / 新浪 7x24 | 待验证，作为补充与兜底 |
| 国外 | Google News RSS（Business/World 主题） | 需验证本地网络可达 |
| 国外 | CNBC / Investing.com RSS | 需验证 |
| 国外 | 东方财富全球财经快讯 | 兜底（国内可访问） |

#### 5.2.3 处理规则

1. **归一化**：`{title, url, source, region, published_at, fetched_at, summary}`
2. **去重**：标题归一化（去标点/大小写/空白）后取 hash，24h 内同 hash 只留最早来源；同事件多源时保留来源权重最高者
3. **排序**：按 `published_at` 倒序，取 TOP10（假设 A4）
4. **落库**：`news_items` 扩展 `region / url / source / hash / rank / fetched_at`，保留 7 天（每日清理）
5. **失败处理**：单源失败不影响其他源；全部失败保留上一批并标 `is_stale`

#### 5.2.4 接口

**状态：已实现（2026-12-08，`services/news.py` + `app/blueprints/news.py`）**
**验收：`deploy/test/verify_home_m1.py` B/C/D 段（时间归一化 / 去重 / 落库幂等 / 24h 活跃窗口 / CSRF / 限流）**

- `GET /api/news?region=cn|intl&limit=10` → `{items:[...], fetched_at, next_fetch_at, is_stale}`
- `POST /api/news/refresh`（CSRF）→ 手动触发一次拉取（限流 1 次/min）

**落地口径（与本文档的差异，均已实测）**
1. `GET /api/news` **只读库、永不阻塞**：数据过期时抛后台线程补拉，本次返回旧数据 + `is_stale=true`；
   同步拉取只发生在 `POST /api/news/refresh`。原因：§1.4 要求三区块互不阻塞，而 RSS 五源单源超时可达 15s×3 重试。
2. 国外源实测（2026-12-08）：CNBC 稳定可用；Google News / FT / BBC 受本机网络策略限制不定时失败，
   Investing.com 持续 403。源级隔离生效，失败源记入 `failed_sources`，不影响其余源。
3. 「24h 内同 hash 只留最早」用 `news_items.title_hash` 唯一索引实现：同事件后续批次只刷新名次与心跳，
   标题/来源/链接保持首次出现者（"保留最早来源"）。
4. 表结构补 `title_hash` 字段（原 `hash` 是"标题+链接"，同事件不同链接去不掉）。

### 5.3 预测栏

#### 5.3.1 需求

- 复用现有三层分析结果（`predictions` + `quotes_snap`），展示当期预测
- **服务端分页**（20/50 每页）+ 排序 + 筛选
- **行点击展开 K 线图（同花顺风格）**
- 顶部概览：当期大盘判断、综合分、方向分布、置信度分布、样本数、数据缺口数

#### 5.3.2 表格列

| 列 | 字段 | 说明 |
|---|---|---|
| 代码/名称 | code / name | 点击 → K 线抽屉；可跳转个股详情 |
| 市场 | market | SH/SZ/HK 标签 |
| 现价 / 涨跌% | quote | 涨红跌绿 |
| PE(TTM) / PB | quote | 港股 PB 修复后展示（见 §11 备注） |
| 方向 | cross.direction | 看涨(红) / 看跌(绿) / 震荡(灰) 徽标 |
| 置信度 | cross.confidence | 高/中/低 |
| 综合分 | cross.composite_score | 0-100，支持排序 |
| 三层摘要 | brief | 基本面/估值/技术面结论 + 缺口 |
| 操作 | — | K 线 / 详情 / 加自选 |

#### 5.3.3 筛选与排序

- 筛选：市场（全部/A股/港股）、方向（全部/看涨/震荡/看跌）、置信度（全部/高/中/低）、仅看有缺口
- 排序：综合分（默认降序）、涨跌幅、置信度、现价
- 期号选择：默认最新一期，可切换历史期（复用 `/api/runs`）

#### 5.3.4 K 线（同花顺风格）

**布局**：主图（蜡烛 + MA5/MA10/MA20 + 十字光标） / 成交量副图 / 指标副图（MACD | KDJ | RSI 切换）

**能力**：

| 能力 | 说明 |
|---|---|
| 周期 | 日 / 周 / 月（周月由日线聚合） |
| 复权 | 前复权（默认，与现价可比）/ 后复权 / 不复权；**必须在图上标注当前口径** |
| 十字光标 | 移动显示当日 OHLC、涨跌幅、成交量、MA 值、指标值 |
| 指标副图 | MACD（DIF/DEA/柱）/ KDJ（K/D/J）/ RSI(14) |
| 区间统计 | 区间涨跌幅、最高/最低、区间成交量（可选） |
| 涨红跌绿 | 阳线红、空心或实心按同花顺习惯；阴线绿 |
| 联动 | 副图与主图十字光标同步 |
| 数据来源 | 优先实时 qfq（腾讯）→ 不足则 `klines` 表 hfq 兜底（现有逻辑，标注口径） |

**复用**：现有前端已有 ECharts Candlestick + `indicators.compute_series`（MA/RSI/MACD/KDJ 序列），扩展为多副图 + 十字联动即可，不重写。

#### 5.3.5 接口

**状态：已实现（2026-12-08，`db.query_predictions` / `predictions_summary` + `services/klines.py`）**
**验收：`deploy/test/verify_home_m1.py` E/F 段（分页 / 筛选 / 排序 / SQL 注入防护 / 周期聚合口径）**

- `GET /api/predictions?run_id=&market=&direction=&confidence=&sort=&order=&page=1&page_size=20` → `{total, page, items:[...], summary:{...}}`
- `GET /api/stock/<market>/<code>/klines?days=120&fq=qfq&period=day&indicators=1`（现有接口扩展 `period`）

**落地补充**
- 「仅看有缺口」依赖新增列 `predictions.gap_count` / `gaps_json`（此前缺口只存在于内存 `cross.gaps`）；
  原 `quotes_snap` 联表取现价/涨跌幅/PE/PB。
- `summary` 按**全期**统计（不受当前页筛选影响），含 `gap_stocks`（有缺口的标的数）与 `gap_items`（缺口条目总数）。
- 排序字段走白名单（`composite_score/change_pct/confidence/price/code`），非法值回落默认；
  分页上限 100，`market=a` 展开为 `SH/SZ/BJ`（北交所归属 A 股）。

---

## 6. 股票池

### 6.1 总体

三个 TAB：**自选池 / 股票池 / 自定义分组**。TAB 状态写入 URL 便于分享与刷新保持。

### 6.2 自选池

#### 6.2.1 字段（参考同花顺 / 东方财富 PC 端）

| 分组 | 字段 |
|---|---|
| 标识 | 代码、名称、市场、货币 |
| 价格 | 现价、涨跌额、涨跌幅、涨速、今开、最高、最低、昨收、振幅 |
| 量能 | 成交量、成交额、换手率、量比 |
| 规模 | 流通市值、总市值 |
| 估值 | PE(TTM)、PB |
| 位置 | 52周最高、52周最低、52周位置(%)、5日涨幅、20日涨幅 |
| 预测联动 | 预测方向、置信度、综合分（若在当期预测池） |
| 管理 | 所属分组（多选，可属多个）、备注、添加时间、操作（K线/详情/移出分组/删除） |

#### 6.2.2 交互（多分组，D8）

- 添加自选：股票池/预测栏/搜索结果/个股详情均可"加自选"；添加时可选择加入哪些分组（默认勾选"默认分组"）
- **一个标的可同时属于多个分组**（D8）；自选池顶部提供分组筛选（全部 / 某分组），列表中"分组"列显示该标的所属全部分组标签
- 删除自选：单条删除 + 批量删除（确认弹窗）；删除自选 = 从所有分组移除并删除该自选记录
- 移出分组：单条/批量"移出某分组"（只删关联，标的其他分组不受影响）
- 加入分组：单条/批量"加入某分组"（幂等，已在组内则忽略）
- 分组管理：新建/重命名/排序/删除；**删除分组只删关联，不删自选记录**；"默认分组"不可删除
- 兜底规则：若某标的被移出所有分组，自动回落"默认分组"（保证标的不丢）
- 排序：任意数值列升/降序
- 刷新：**5s 自动刷新开关**（默认开），显示倒计时与"数据更新于 hh:mm:ss"；非交易时段自动降频至 30s 并提示
- 列自定义（二期）：显示/隐藏列、列顺序持久化

#### 6.2.3 5s 刷新的技术约束（关键）

| 约束 | 设计 |
|---|---|
| 外网调用量 | 自选 N 只 → 腾讯批量接口 50 只/批 → ⌈N/50⌉ 次调用；后端缓存 TTL 3s，前端 5s 轮询不会叠加 |
| 并发击穿 | 单飞（singleflight）：同一时刻同 key 只发一次外网请求，其余等待结果 |
| 非交易时段 | 后端按市场状态返回缓存并延长 TTL，前端降频 |
| 失败降级 | 返回上一份快照 + `is_stale=true` + 数据时间，UI 标黄 |
| 交易时段判断 | 复用 §5.1.3 状态机；自选跨市场时按"任一市场交易中"决定是否高频 |
| 前后端 | 前端 5s 轮询（简单可靠）；二期可换 SSE/WS 推送 |

#### 6.2.4 接口

- `GET /api/watchlist?group_id=` → `{items:[...含实时字段与 group_ids...], groups:[...], fetched_at, is_stale, next_refresh_sec}`（`group_id` 省略=全部）
- `POST /api/watchlist`（CSRF）`{code, market, group_ids?:[], note?}` → 幂等添加（已存在则合并 group_ids）
- `DELETE /api/watchlist/<id>`（CSRF）→ 删除自选（连带清空分组关联）
- `POST /api/watchlist/batch`（CSRF）`{action: delete|add_to_group|remove_from_group, ids:[], group_id?}`
- `PATCH /api/watchlist/<id>`（CSRF）`{group_ids?:[], note?, sort_order?}`
- `GET /api/watchlist/quotes`（轻量轮询专用，只返价格类字段）

### 6.3 股票池（全量）

#### 6.3.1 需求

- 市场 TAB：**A股 / 港股 / 美股 / KOSPI**
- 默认展示**热点股**（复用现有热股池逻辑 + 美股热度代理）
- 支持**实时搜索**（代码 / 名称 / 拼音首字母），搜索结果与默认列表均可"加自选"
- 支持分页、排序、基础筛选（市场内）

#### 6.3.2 关键设计：全量主数据落库

全量个股（A 股 ~5400、港股 ~2600、美股 10000+）**不能实时拉外网**，必须落本地库：

```
stock_master(code, market, name, name_pinyin, name_en, currency, lot_size,
             is_hot, hot_rank, hot_source, is_st, list_date, updated_at)
  UNIQUE(code, market)  + INDEX(name) + INDEX(name_pinyin) + INDEX(is_hot, market)
```

- 同步任务：每日 1 次（建议 08:00），分页拉取全市场列表（东财 `clist` 分页），幂等 upsert
- 热点标记：同步时写入 `is_hot/hot_rank`（A股：东财人气榜 ∪ 同花顺热股；港股：成交额/涨幅榜；美股：成交额榜）
- 搜索：本地 `LIKE` + 前缀索引（代码/拼音首字母优先），P95 < 300ms；结果按"热点优先 + 匹配度"排序
- 兜底：本地库无结果时，尝试一次外网模糊检索（限流），并标注"来自外部检索"

#### 6.3.3 各市场数据源

| 市场 | 列表/热点 | 快照 | K线 | 状态 |
|---|---|---|---|---|
| A股 | 东财 clist 全量 + 人气榜/同花顺热股 | 腾讯 sh/sz | 腾讯 ifzq | 现有可用 |
| 港股 | 东财 clist（m:116）全量 + 成交额/涨幅榜 | 腾讯 hk | 腾讯 hkfqkline | 现有可用（PB 已修；**单位口径 2026-12-10 修正**） |
| 美股 | 东财 clist（m:105/106/107）+ 成交额榜 | 腾讯 us（**独立布局，已实测**） | **东财 push2his**（腾讯 us 通道已退化） | **已落地 2026-12-10** |
| KOSPI | 公开源不可靠 | — | — | **仅指数；个股列为二期/受限**（见 §14 Q3） |

**美股实测结论（2026-12-10，Q10 三个「待验证」全部落定）**

| 能力 | 结论 | 证据 |
|---|---|---|
| 东财 clist US | 可用，**13909 只** | 按 `fid=f12&po=0` 代码升序翻页，零重叠；`pz` 上限 100（传 500 仍回 100） |
| 美股成交额榜 | 可用（**含 ETF**） | MU/NVDA/SPY/QQQ 居前，作为热度代理口径 |
| 腾讯 us 快照 | 可用，但**字段布局独立于港股** | PB 在 f[51] 非 f[58]；股息率 f[52] 非 f[47]；东财 detail 逐值交叉验证 |
| 腾讯 us K线 | **不可用** | fqkline/usfqkline/newfqkline/kline **四通道都只回 2 根**；同参数 hk00700 回 300 根、sh600519 回 301 根，证明是源退化不是参数错 |
| 东财 us K线 | 可用 | AAPL **10648 根全历史**，日/周/月原生（klt=101/102/103）+ 三口径（fqt=0/1/2） |

**关键实现约束（踩过的坑，改动前必读）**

1. **K 线参数必须 `beg=0&end=20500101`**（开区间）。用具体日期区间会被服务端直接断连（`RemoteDisconnected`）。
2. **两套代码口径必须桥接**：东财清单落库用下划线（`BRK_B`，库内 534 只），腾讯只认点号（`usBRK.B`）；
   `usBRK_B` / `usBRKB` 一律回 `pv_none_match`。反之用户贴 `AAPL.OQ` 也要先剥交易所后缀。
   `BRK.B` 的点号是**股票类别**不是交易所，见点就切会取成 `BRK`（A 类股，价差千倍）。
   交易所后缀实测集合：`OQ`/`N`/`A`/`P`/`AM`（`AM` 是 ARCA 挂牌 ETF，如 `SPY.AM`）。
3. **量/额/市值单位随市场变**（东财 f47/f48/f116 逐值交叉验证，港股 00700/09988/01024 三只互证）：

   | 市场 | 成交量 f[36] | 成交额 f[37] | 市值 f[44]/f[45] |
   |---|---|---|---|
   | A股 | 手 | **万元**（不换算） | **亿元**（不换算） |
   | 港股 | **股** | **港元** → /1e4 得万港元 | **亿港元**（不换算） |
   | 美股 | **股** | **美元** → /1e4 得万美元 | **亿美元**（不换算） |

   注意 **f[45] 本来就是「亿」**，再除 1e4 会把 5.12 万亿美元写成 5.12 亿美元。
   港股此前一直按 A 股单位展示，**成交额虚报 1 万倍**（52 万亿港元），本轮一并修正。
4. **美股周/月是东财原生周期，不能再走日线聚合**（否则周线被当日线再合成"月"，时间轴整体错位）。
   K 线接口回传 `source` / `period_mode`（`native` / `aggregated` / `daily`）让口径可自证。
5. **东财 push2his 有熔断**（连续 5 次失败冷却 120s）。生产每日少量取数不触发，
   但全池回测若纳入美股需控速。探针密集请求会触发，期间该 host 全部短路返回 None。

**范围边界（本轮只做底座，不做预测）**

- 美股热点**单独取**（`build_hot_map(with_us=True)`），**不并进 `build_stock_pool()`** ——
  后者是预测流水线输入，塞进去会让 pipeline 开始预测美股，超出 §6.3 范围。
- 个股页无预测记录时回落 `master + quote`，`predicted=false` + `note` 如实标注
  「暂未纳入每日预测流水线，评分/方向/置信度无数据（不估算）」，**不编造评分**。
- ST 是 A 股独有制度，美股 `is_st` 恒 0。

#### 6.3.4 接口

- `GET /api/pool/stocks?market=A|HK|US|KR&hot=1&q=&page=&page_size=&sort=` → `{total, items, hot_updated_at, sync_at}`
- `POST /api/pool/sync`（CSRF，管理动作）→ 手动触发全量同步（限流 1 次/10min）

### 6.4 自定义分组（多分组，D8）

- 展示所有分组（默认分组置顶），每组显示：分组名、个股数、组内个股表格（字段同自选池）
- 同一标的可出现在多个分组中（各组独立展示，互不影响）
- 支持：新建分组、重命名、排序、删除（**删除分组只解除关联，不删自选记录**；默认分组不可删）
- 支持组内个股：移出本组（标的其他分组保留）、跳 K 线、跳详情
- 支持"把已有自选加入本组"（从自选池选择器批量加入）
- 空分组显示引导态（"从股票池添加个股"）

#### 6.4.1 接口

- `GET /api/groups` → `[{id, name, sort_order, is_default, count}]`
- `POST /api/groups`（CSRF）`{name}`
- `PATCH /api/groups/<id>`（CSRF）`{name?, sort_order?}`
- `DELETE /api/groups/<id>`（CSRF）→ 只解除关联；若导致标的无分组，自动回落默认组
- `GET /api/groups/<id>/stocks` → 组内个股（同一标的可能同时出现在多组）

---

## 7. 报告池

- **保留现有逻辑**（报告列表、报告详情、HTML 报告查看、期号切换）
- 本期仅做：路由迁移到 `#/reports`、列表列补充（样本数/命中率/大盘判断）、与首页预测栏的期号联动
- 报告内容优化项由用户后续提出（§14 Q8）

接口沿用：`GET /api/runs`、`GET /api/report/<run_id>`、`GET /api/report/<run_id>/html`

**状态：已实现（2026-12-10）**

- **路由**：`#/reports` 为报告池、`#/reports/<run_id>` 直达详情；`#/runs`、`#/report/<id>`
  保留为兼容别名（旧书签不失效），侧栏经 `menuAlias` 统一高亮「报告中心」
- **列表列**：期号（非交易日打标）/ 生成时间 / 执行日 / **大盘判断**（无则「未研判」）/
  综合分 / **样本数**（副行消息数）/ **命中率** / 操作（明细·预测栏·原始报告）。
  顶部四项概览 + 「仅看已对账」筛选 + limit 30/50/100/200
- **期号联动（双向）**：列表「预测栏」→ `#/home?run_id=<id>`，首页加载后自动选中该期；
  首页预测栏「报告明细」→ `#/reports/<当前期>`；详情页「在首页预测栏看本期 / 回报告池」
- **命中率口径（关键，不可含糊）**：新增 `db.run_hit_stats()` / `list_runs_with_hits()`，
  一次 `GROUP BY` 聚合避免 N+1。三态严格区分——
  `hit IS NULL` = **未对账** → `rate=null`，前端显示「未对账」；
  `hit=0` = 对账了没中 → 真 `0.0%`。**分母是已对账数，不是预测总数**；
  整体命中率**按条加权**（Σhits/Σsettled），不是各期百分比简单平均。
  `/api/runs` 随列表下发 `hit_note` 口径说明，`/api/report/<id>` 的 `hit_stats` 与列表同源同值
- **验收**：`deploy/test/verify_reports.py` 56/56（造数覆盖三态全形态）+
  `deploy/test/smoke_reports_http.py` 59/59（生产库逐值对账）+
  前端 `render-smoke-indicators.js` 新增 5 个报告池场景

---

## 8. 回测管理

### 8.1 指标管理

#### 8.1.1 定位

"指标"= 可被分析层与回测层共用的**参数化计算单元**。分两类：

| 类别 | 内容 | 影响 |
|---|---|---|
| 技术指标 | MA(5/10/20/60/120/250)、MACD(12/26/9)、RSI(14)、KDJ(9/3/3)、量比(5/20)、52周位置 | 分析层技术面 + 回测策略信号 |
| 分析规则 | 现有 43 项阈值（三层权重、方向阈值、基本面/估值/技术面/大盘/回测阈值） | 预测打分 |

#### 8.1.2 功能

- 指标列表：名称、类型、参数、启用状态、适用范围（分析/回测/两者）、当前版本号
- 参数编辑：表单化编辑 + 范围校验 + 影响提示（如"修改 RSI 周期会影响技术面打分与 rsi 策略信号"）
- **版本管理（为回测可复现服务）**：每次保存生成新版本（`indicator_versions`），记录参数快照、修改人、修改时间、备注；支持回滚
- 规则分组展示：三层权重与方向阈值 / 基本面 / 估值 / 技术面 / 大盘 / 回测
- 校验：权重和=1（w_fund+w_val+w_tech）、阈值单调性（如 dir_bull > dir_bear）、类型与区间

#### 8.1.3 与回测的关系（关键）

回测任务创建时**绑定指标参数版本快照**（`params_snapshot` JSON），回测结果记录该快照 ID 与内容 → 任何历史回测都能复现，不受后续参数修改影响。

### 8.2 回测管理

#### 8.2.1 回测类型

| 类型 | 说明 | 引擎 |
|---|---|---|
| 单标的策略回测 | 标的 × 策略(ma/rsi/pred) × 参数 × 区间 | 现有 `backtest.backtest` |
| 全池预测跟随 | 等权 sleeve 组合 + 分方向前瞻 + 分标的 | 现有 `pred_pool_report` |
| 置信度加权组合 | 日频近似口径 | 现有 `weighted_pool_curve` |
| 预测对账 | 往期预测命中率统计 | 现有 `run_backtest` / `backtest_summary` |

#### 8.2.2 新建回测（表单）

| 字段 | 说明 | 默认 |
|---|---|---|
| 名称 | 便于识别 | 自动生成 |
| 类型 | 见上 | 单标的 |
| 标的/池 | 代码+市场 或 全池 | — |
| 策略 + 参数 | ma(fast/slow) / rsi(period/low/high) / pred | ma(5,20) |
| 区间 | since ~ end | 2023-01-01 起 |
| 初始资金 | — | 1,000,000 |
| 佣金 / 印花税 / 滑点 | — | 0.0003 / 0.0005 / 0 |
| 止损 | %（0=关） | 0 |
| 指标参数版本 | 下拉（默认当前版本） | 当前 |

#### 8.2.3 异步执行与持久化（核心新增）

**现状问题**：全池回测是同步 HTTP 请求 + 5min 内存缓存，重计算易 OOM、结果不可回溯。

**目标设计**：

```
POST /api/backtest/runs            → 创建任务（status=pending），立即返回 run_id
worker（独立容器/进程）消费任务     → status=running，写 progress
完成                                → status=succeeded，写 bt_metrics / bt_equity / bt_trades
失败                                → status=failed，写 error
GET /api/backtest/runs/<id>        → 轮询状态 + 结果
```

**持久化表**：

| 表 | 内容 |
|---|---|
| `bt_runs` | id、name、type、strategy、params_json（含指标版本快照）、universe_json、start_date、end_date、init_cash、commission、stamp_tax、slippage_bps、stop_loss_pct、status、progress、error、created_at、started_at、finished_at、duration_sec |
| `bt_metrics` | run_id、total_return_pct、ann_return_pct、max_drawdown_pct、sharpe、calmar、buy_hold_pct、excess_pct、n_trades、n_open、win_rate_pct、profit_factor、avg_win_pct、avg_loss_pct |
| `bt_equity` | run_id、date、equity、bench_equity（组合曲线 + 基准曲线） |
| `bt_trades` | run_id、seq、entry_date、entry_price、exit_date、exit_price、shares、ret_pct、reason |
| `bt_per_stock` | run_id、code、market、bars、n_preds、n_bull、pred_return_pct、buy_hold_pct、excess_pct、max_dd_pct、n_trades、win_rate（全池模式分标的） |

**容量控制**：单次回测 `bt_equity` 行数 = 交易日数（单标的 ~700 行/年，组合 ~2000 行）；保留策略：保留最近 N=500 次回测，超出归档/清理（可配置）。

#### 8.2.4 横向对比（本期重点）

- 列表页支持多选（2-5 组）→ 点击"对比"
- **对比视图**：
  1. 指标对比表：行=指标（累计/年化/最大回撤/夏普/Calmar/胜率/盈亏比/交易次数/超额/基准），列=回测；最优值高亮
  2. 净值曲线叠加：多条曲线 + 基准虚线；支持对数坐标、区间缩放
  3. 差异归因：自动列出"参数差异"（哪些参数不同）与"区间差异"，帮助解释差异来源
  4. 排名：按选定指标排序
- **对比组保存**：`bt_compare_groups(id, name, run_ids_json)`，便于复看
- 分组对比维度建议：同标的 不同策略 / 同策略 不同参数 / 同参数 不同区间 / 同参数 不同费率

#### 8.2.5 接口

- `GET /api/backtest/runs?status=&type=&page=` → 任务列表
- `POST /api/backtest/runs`（CSRF）→ 创建
- `GET /api/backtest/runs/<id>` → 状态 + 绩效
- `GET /api/backtest/runs/<id>/equity` → 曲线
- `GET /api/backtest/runs/<id>/trades?page=` → 交易明细
- `DELETE /api/backtest/runs/<id>`（CSRF）
- `POST /api/backtest/compare` `{run_ids:[...]}` → 对比数据
- `GET/POST /api/backtest/compare-groups`
- 兼容保留：`GET /api/backtest/stock/...`、`GET /api/backtest/pool`（改为读已持久化结果或触发任务）

---

## 9. 配置管理

> 2026-12-29 起本页（侧栏名「规则与研判」）按能力拆为 3 个页签：**规则与研判 / LLM 研判配置 / 系统配置**，
> 页签级需求、路由与验收见 `docs/PRD-规则与研判Tab拆分.md`；本文 §9.1–§9.3 的能力口径不变。

### 9.1 模型配置

沿用现有能力并补齐：

- 启用开关、API Base、API Key（掩码显示）、模型名
- 连通性测试（现有 `_test_llm_connection`）
- 降级策略说明：未配置/调用失败 → 自动降级为规则叙事，并在报告与首页标注引擎来源
- 新增：调用统计（最近调用时间、成功率、平均耗时）——便于判断 LLM 是否值得开

**状态：已实现（2026-12-10）**

落地口径（几处刻意的设计约束，改动时不要破坏）：

- 统计唯一数据源是新表 `llm_calls`（一行 = 一次真实 HTTP 调用），
  由 `llm._chat()` 与连通性测试实测埋点，**没有任何估算或补数**。
  未配置/未启用**不记调用**，否则成功率被空跑稀释。
- **成功率与采用率分开**：`ok` = HTTP 拿到响应；`used` = 输出通过 JSON 与枚举校验、
  真正写进本期结论。`ok=1 且 used=0` 就是「接通了但输出不合规」，同样降级为规则叙事。
- 连通性测试 `kind=connectivity_test` 单独成组，**不混进研判成功率**（`business` 段排除它）。
- 无记录时 `success_rate` / `avg_sec` 返回 `null`，前端显示「—」，**不假报 0%**。
- `runs` 新增 `engine` / `llm_used` / `engine_note` 三列，由 `save_run` 落库、
  `/api/predictions` 下发。首页预测栏据此标注三态：
  `LLM 研判 · <model>` / `确定性规则`（附降级原因）/ `引擎未记录`。
- **历史期与非交易日一律留 NULL**，前端显示「引擎未记录」「未研判」，
  **不回填成 rule**——那等于替库编数据。
- 接口：`GET /api/settings/llm/stats?days=7|30|90|0`（0 = 全量，上限 365）。

### 9.2 系统配置（新增）

| 配置项 | 默认 | 说明 |
|---|---|---|
| 指数刷新间隔 | 10s | 交易时段 |
| 自选刷新间隔 | 5s | 交易时段；非交易时段自动 30s |
| 新闻拉取间隔 | 5min | 后端定时任务 |
| 股票池全量同步时间 | 每日 08:00 | 后端定时任务 |
| pipeline 执行时间 | 每日 22:00 | 沿用；**需加交易日守卫（P0-1）** |
| 数据保留天数 | 新闻 7 天 / 回测 500 次 / 报告永久 | — |
| 数据源开关 | 东财/腾讯/新浪/RSS | 便于单源故障时手动摘除 |

### 9.3 任务状态（新增，可观测性）

展示定时任务与异步任务的最近执行记录：任务名、上次执行时间、状态、耗时、错误摘要；支持手动重跑（限流）。

**状态：已实现（2026-12-10）** —— 页面挂 `#/settings/tasks`（配置管理第三块），
入口在设置页系统配置卡片内。执行记录四态（含 `skipped` 及跳过原因）、耗时按量级换算、
错误摘要点击看全文；回测队列真实计数；白名单四项手动重跑（`run_pipeline` /
`sync_calendar` / `sync_stock_master` 走后台子进程 202，`requeue_backtests` 走 DAO 200），
同任务 5 分钟限流并倒计时禁用按钮。限流以 `task_logs` 落库时间判定，worker 重启不会绕过
（原内存字典方案在 gunicorn `--max-requests 10` 下每十来个请求就失效，本轮已修）。
配套修复：`sync_calendar.py` 原先不写 `task_logs`（定时同步在页面上不可见），本轮补留痕。
验收：`smoke_tasks_http.py` 41 项 + `verify_backtest_async.py` 122 项 + 前端冒烟 31 项断言。

### 9.4 接口

- `GET/POST /api/settings/llm`（沿用 `/api/settings`）
- `GET/POST /api/settings/system`（CSRF）
- `GET /api/tasks`、`POST /api/tasks/<name>/run`（CSRF）

---

## 10. 数据模型变更汇总

### 10.1 新增表

| 表 | 用途 | 关键约束 |
|---|---|---|
| `stock_master` | 全量个股主数据 | UNIQUE(code, market) |
| `watch_groups` | 自选分组 | name UNIQUE；`is_default` 标记默认组（不可删） |
| `watchlist` | 自选个股（**不含 group_id**） | UNIQUE(code, market) |
| `watchlist_groups` | 自选×分组多对多关联（D8） | PK(watch_id, group_id)；双 FK，级联删除 |
| `index_quotes` | 指数快照（可选，用于休市展示与历史） | PK(market, code, date) |
| `index_daily` | 指数日线（用于"前 1 交易日开/收"） | PK(code, market, date) |
| `market_calendar` | 交易日历 | PK(market, date) |
| `news_items`（扩展，非新表） | 新闻落库 | 新增 region/hash/`rank`/fetched_at（`url` 已存在） |
| `bt_runs` / `bt_metrics` / `bt_equity` / `bt_trades` / `bt_per_stock` | 回测持久化 | run_id FK |
| `bt_compare_groups` | 对比组 | — |
| `indicator_versions` | 指标/规则参数版本 | UNIQUE(kind, version) |
| `task_logs` | 定时/异步任务执行记录 | — |

**自选多分组结构（D8）**：

```
watchlist(id, code, market, note, sort_order, created_at)         -- UNIQUE(code, market)
watch_groups(id, name, sort_order, is_default, created_at)       -- name UNIQUE
watchlist_groups(watch_id, group_id, created_at)                 -- PK(watch_id, group_id)
```

- 查询某分组的自选：`watchlist JOIN watchlist_groups ON ... WHERE group_id=?`
- 查询某标的所属全部分组：`SELECT group_id FROM watchlist_groups WHERE watch_id=?`（列表页一次性批量取，避免 N+1）
- 约束：标的至少属于一个分组——移除最后一个分组关联时自动补默认组（应用层保证，不靠数据库约束）

### 10.2 变更表

| 表 | 变更 |
|---|---|
| `predictions` | **新增 `target_date`**（预测目标交易日，P0-1 修复核心）、`confidence_score`（P0-3）、`run_type`（区分正式/手动）、`gap_count` + `gaps_json`（M1 预测栏「仅看有缺口」筛选，缺口此前只在内存） |
| `runs` | 新增 `is_trading_day`、`skipped_reason` |
| `news_items` | 见上；M1 追加 `title_hash` + **唯一索引 `uq_news_title_hash`**（同事件多源去重，原 `hash` 是"标题+链接"去不掉同事件不同链接）。pipeline 写入行 `title_hash` 为 NULL，唯一索引允许多个 NULL，既有 INSERT 不受影响 |

### 10.3 Schema 管理（已定：仅 MySQL）

**决策（2026-12-07）**：**2.0 只保留 MySQL，彻底移除 SQLite 后端。**

理由（实测确认）：
1. `db.py` 现在靠"写两遍"硬扛方言差异，1.x 已出现漂移（SQLite 缺 `idx_runs_time`、缺 `reports` 外键）。
2. `_q()` 用 `sql.replace("?", "%s")` 全文替换占位符——2.0 要存 JSON 字段，一旦 JSON 文本里出现字面量 `?`，MySQL 侧会拼出错误 SQL 而 SQLite 侧正常，**只在生产环境炸**。
3. `INSERT OR REPLACE`（SQLite）语义是**先删后插**，会换 rowid、动自增主键、触发外键级联；`ON DUPLICATE KEY UPDATE`（MySQL）是原地更新。两者不等价，而回测持久化要做横向对比，状态不一致会直接污染对比结果。
4. 2.0 要加 15 张新表，双写意味着 30 段 DDL + 每个写入函数两套 SQL，漂移几乎必然。
5. 生产本就是 Docker + MySQL 8.0；本地开发起个 MySQL 容器成本几乎为零。

**落地方式**：

| 文件 | 职责 |
|---|---|
| `deploy/schema/schema_2_0.sql` | **唯一 schema 定义源**。分三段：`@section: tables` / `alter_columns` / `indexes` |
| `deploy/migrate_2_0.py` | 幂等迁移：建表用 `CREATE TABLE IF NOT EXISTS`；加列/加索引先查 `information_schema` 再执行（MySQL 8.0 **不支持** `ADD COLUMN IF NOT EXISTS` 与 `CREATE INDEX IF NOT EXISTS`） |
| `deploy/test/seed_legacy_db.py` | 用 `db.py` 原样 1.x DDL 造真实遗留库 |
| `deploy/test/verify_upgrade.py` | 升级后核对：数据零丢失、默认值、索引、外键、D8 级联语义 |

**M0 待办**：`db.py` 改为读 `schema_2_0.sql`（删除 `SCHEMA_MYSQL` / `SCHEMA_SQLITE` / `_q()` / 各写入函数的 if-else 双分支）—— **已完成（2026-12-07）**；`deploy/migrate_sqlite_to_mysql.py` **已删除**（2.0 只保留 MySQL，SQLite 迁移路径不再需要）。

**实测结果（2026-12-07，MySQL 8.0.41）**：
- 全新空库 → 一次建齐 22 张表（7 旧 + 15 新）+ 9 列 + 7 索引 + 默认自选分组
- 1.x 真实库 → 新建 15 表 / 加 9 列 / 加 7 索引，**存量数据零丢失**，新增列默认值正确（`run_type='scheduled'`、`region='domestic'`、其余 NULL 待回填）
- 重复执行 → 22/9/7 全部跳过，无报错
- `--expect-existing` 对空库正确拒绝；`--dry-run` 不落库
- 8 个外键就位；D8 级联语义验证通过（删分组只解除关联、删自选级联清理关联）

---

## 11. 数据源矩阵与降级策略

| 数据 | 主源 | 备源 | 频率 | 已知问题 / 备注 |
|---|---|---|---|---|
| A股指数 | 东财 ulist.np | 腾讯 | 10s | 现有可用 |
| 港股/美股/亚太/欧洲指数 | 东财 ulist.np | 腾讯（港股/美股部分） | 10s | 现有 `_MARKET_SECS` 已含 KOSPI(100.KS11) |
| 指数日线 | 东财/腾讯 K线 | — | 每日 1 次 | 新增（用于前 1 交易日开/收） |
| A股热股 | 东财人气榜 ∪ 同花顺热股 | — | 每日/每期 | 现有；**需修市场映射兜底（P0-5）** |
| 港股热股 | 东财成交额榜 ∪ 涨幅榜 | — | 每日/每期 | 现有（热度代理口径，需在 UI 标注） |
| 美股热股 | 东财成交额榜（m:105/106/107） | — | 每日 | **待验证** |
| 全量股票列表 | 东财 clist 分页 | — | 每日 1 次 | 新增 |
| 个股快照（A/港） | 腾讯 qt.gtimg.cn 批量 | 东财 | 5s | **港股 PB 字段错位需修（P0-2）**；港股成交额单位与 A 股不一致 |
| 个股快照（美股） | 腾讯 us 前缀 | 东财 | 5s | **字段布局待验证** |
| 个股 K 线（A/港） | 腾讯 ifzq（qfq/hfq） | `klines` 表 | 按需 + 每日落库 | 现有 |
| 个股 K 线（美股） | 腾讯（待验证） | — | 按需 | **待验证** |
| 财务指标 | 东财 F10 | — | 每期 | 现有；港股部分标的取不到（已如实标注） |
| 新闻（国内） | 东财 7x24 | 财联社/新浪 | 5min | ✅ 实测 200（需 `req_trace`） |
| 新闻（国外） | Google News RSS / CNBC RSS / Investing.com RSS / BBC Business RSS / FT RSS | 东财全球快讯 | 5min | ✅ 实测 5 个源全部 200；**Reuters RSS 已失效需移除**；容器需走代理（§11.2） |
| KOSPI 指数 | 东财 100.KS11 | — | 10s | 现有 |
| KOSPI 个股 | 无可靠公开源 | — | — | **本期不做（二期评估）** |

**统一降级原则**：任何源失败 → 备源 → 缓存最后一份（标 `is_stale` + 数据时间）→ 页面显式提示"数据可能过期"，**禁止用估算值填充**（延续现有防幻觉红线）。

### 11.2 容器走宿主机 FlClash 代理（D9）

#### 11.2.1 宿主机实测现状（2026-12-07 两次探测）

| 项 | 实测值 | 影响 |
|---|---|---|
| 代理客户端 | **FlClash**（`FlClash.exe` + `FlClashCore.exe`，mihomo 内核） | 非 Clash Verge，配置在 `%APPDATA%\com.follow\clash\` |
| 运行时配置 | `config.yaml`：`mixed-port: 7890`、`allow-lan: false`、`mode: rule`、`ipv6: false` | **allow-lan=false → 容器访问不到** |
| 订阅 profile | `profiles/*.yaml` 内写的是 `allow-lan: true` + `external-controller: 127.0.0.1:9090` | 运行时被 FlClash 应用层开关覆盖为 false |
| TUN 模式 | `tun.enable: false`，且 `ipconfig` 无 Meta/utun 虚拟网卡 | 未开 TUN，不能靠虚拟网卡透明代理 |
| DNS | `enhanced-mode: fake-ip`，`fake-ip-range: 198.18.0.1/16` | **容器内不能自行解析域名**，必须让域名在代理端解析 |
| 端口监听（第一次） | 7890 **无任何监听** | 代理未生效 |
| 端口监听（第二次，用户已打开 FlClash） | `127.0.0.1:7890 LISTENING`（PID 99712 = FlClashCore），**仅回环** | 宿主机代理已可用；**容器仍访问不到**（需 `0.0.0.0`） |
| Docker Desktop | 4.80.0 已安装，**daemon 仍未运行** | 容器侧连通性未实测 |
| 默认网关 | `192.168.4.1`（物理网卡直连） | 流量未被虚拟网卡接管 |

> 本机 `wsl` 命令被安全策略禁用、Docker daemon 未启动 → **容器侧连通性仍未验证**；但**宿主机侧代理与数据源可达性已完整实测**（见 §11.2.4）。

#### 11.2.2 落地方案（已实测打通）

> **重要更正（容器侧实测后）**：**不需要开 allow-lan**。Docker Desktop 把 `host.docker.internal`（实测解析为 `192.168.65.254`）的请求**转发到宿主机 `127.0.0.1`**，因此即使 FlClash 只监听回环，容器也能连上 `host.docker.internal:7890`（实测 TCP 连接成功 + 14/14 请求通过）。
> allow-lan 与防火墙放行**仅在非 Docker Desktop 环境**（原生 Linux Docker、WSL2 内直接跑 docker）才需要。

**第 1 步（可选）｜FlClash 局域网监听**

- Docker Desktop 环境下**可跳过**（已实测无需）
- 若将来迁到原生 Linux Docker / WSL2 内 docker：打开 FlClash「允许局域网连接」，并确认 `netstat` 显示 `0.0.0.0:7890 LISTENING`（当前为 `127.0.0.1:7890`）

**第 2 步（可选）｜Windows 防火墙放行 7890 入站**

- Docker Desktop 环境下**实测未拦截，可跳过**
- 非 Docker Desktop 环境执行：
  ```powershell
  New-NetFirewallRule -DisplayName "FlClash-Docker" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 7890
  ```

**第 3 步（必需）｜compose 注入代理环境变量（NO_PROXY 必须含国内数据源域名）**

```yaml
services:
  web:
    environment:
      HTTP_PROXY:  http://host.docker.internal:7890
      HTTPS_PROXY: http://host.docker.internal:7890
      NO_PROXY:    localhost,127.0.0.1,mysql,host.docker.internal,eastmoney.com,gtimg.cn,10jqka.com.cn
  worker:
    environment:
      HTTP_PROXY:  http://host.docker.internal:7890
      HTTPS_PROXY: http://host.docker.internal:7890
      NO_PROXY:    localhost,127.0.0.1,mysql,host.docker.internal,eastmoney.com,gtimg.cn,10jqka.com.cn
```

- `host.docker.internal` 是 Docker Desktop 内置的宿主机域名（实测 `192.168.65.254`）；非 Docker Desktop 环境需加 `extra_hosts: ["host.docker.internal:host-gateway"]`
- **`NO_PROXY` 必须包含 `mysql` / `localhost` / `127.0.0.1`**，否则容器内访问数据库或自身服务会被送进代理（表现为"能登录、其余全 404/连接失败"）
- **`NO_PROXY` 必须包含国内数据源域名**（`eastmoney.com,gtimg.cn,10jqka.com.cn`）——**已实测：东财 `ulist.np` 指数接口经代理会 ProxyError**，详见 §11.2.3 坑 1

**构建期也要代理**（已实测通过）：

```bash
docker compose build \
  --build-arg HTTP_PROXY=http://host.docker.internal:7890 \
  --build-arg HTTPS_PROXY=http://host.docker.internal:7890
```

> 不要把代理写进 `Dockerfile` 的 `ENV`（会固化进镜像并泄漏到生产）。

#### 11.2.3 坑清单（按踩坑概率排序，已实测项标 ✅）

| # | 坑 | 说明 | 对策 |
|---|---|---|---|
| 1 | ✅ **国内源经代理会失败** | 实测：`push2.eastmoney.com` 的 **`ulist.np`（指数接口）经代理报 ProxyError**，而 `clist` 正常；直连则 9/9 全通。原因是该请求被 FlClash 规则判到海外节点 | **`NO_PROXY` 加入 `eastmoney.com,gtimg.cn,10jqka.com.cn`**（已验证 13/14 通过）；或在 FlClash 加 `DOMAIN-SUFFIX,eastmoney.com,DIRECT` |
| 2 | **fake-ip + 容器自解析** | FlClash 是 fake-ip（198.18.0.1/16），容器若自己解析域名会拿到假 IP，直连必失败 | 必须用 HTTP 代理模式（域名在代理端解析）；**不要**在容器里把 DNS 指向 198.18.0.1 |
| 3 | ✅ **allow-lan 未开 / 只监听 127.0.0.1** | 实测当前为 `127.0.0.1:7890`，容器访问 `host.docker.internal:7890` 会连接被拒 | 第 1 步验证必须看到 `0.0.0.0:7890` |
| 4 | **NO_PROXY 缺 mysql/localhost** | 容器访问 `mysql` / `127.0.0.1` 被送进代理 | 显式配置 NO_PROXY（见上） |
| 5 | **防火墙拦截 WSL2 网段** | 连接超时（非拒绝） | 第 2 步放行入站 |
| 6 | **构建期无代理** | `pip install` 卡住/失败 | 用 `--build-arg` 传代理 |
| 7 | ✅ **用 curl 测会误判** | 实测 `curl`（Windows schannel）访问东财 `ulist.np` 报 `server closed abruptly`，但 `requests` 直连 200 | **验证一律用 Python requests**，不要用 curl 判断接口可用性 |
| 8 | **httpx 不读代理** | 现有代码全用 `requests`（Session 默认 `trust_env=True`，自动读环境变量）✓；注意 `trust_env` 是 **Session 属性**不是请求参数 | provider 层统一封装 HTTP 客户端，代理配置集中一处 |
| 9 | **代理不可用时全站数据瘫痪** | 所有外网数据源都走同一出口 | 代码侧保留"直连降级"开关（`SF_PROXY` 可空）；代理挂时至少国内源可直连 |
| 10 | ✅ **东财 `push2` 是 IP 级限流，触发后整个域名被掐断，且会反复触发** | 2026-12-07 实测：连续高频请求 `ulist.np` 后，**`clist` 也一起变成 `RemoteDisconnected`**（0.1s 内快速断开，非超时）。**宿主机直连同样复现**，确认与代理/容器无关，是本机出口 IP 被临时封禁。**当天两次触发**（17:00、17:22），中间约 25-30 分钟自愈后恢复正常。Referer / Origin / UA 均**不是**触发条件 | ① 指数/榜单数据必须走**后端缓存 + singleflight**（见 §5.1，TTL 3s），把对东财的实际请求压到 ≤1 次/3s；② **东财失败时降级腾讯** `qt.gtimg.cn`（已验证限流宽松，0.20s 返回）；③ 加**熔断**：连续 N 次失败后冷却 M 分钟，避免 `HTTP_RETRIES=3` + `HTTP_BACKOFF` 线性重试把封禁时间拉长；④ **5s 刷新只打后端缓存，绝不直连数据源** |
| 11 | ✅ **国外源会单源链路抖动，且是整体性的短暂窗口** | 2026-12-07 17:20 实测：**Google News 连续 15/15 `SSLError`**（0.08s 极快失败，非超时），约 3 分钟后自行恢复并 45/45 全通；同一窗口内 BBC / CNBC 仍 100% 正常 → 单源抖动，不是配置问题。mihomo `tcp-concurrent` + 节点 URLTest 切换可能加剧 | ① 消息栏每个源**独立重试**（现有 `HTTP_RETRIES=3` 已满足，但要确保失败源不阻塞其他源）；② **源级隔离**：单个源失败只降级该源，不清空整栏；③ 国外栏保留 2 个以上源做互备；④ 前端展示"某源暂不可用"而非空白 |

#### 11.2.4 验证步骤（部署后逐条执行）

```bash
# 1) 宿主机自测代理可用
curl -x http://127.0.0.1:7890 -sS -o /dev/null -w "%{http_code}\n" https://www.google.com

# 2) 容器内走代理访问国外
docker compose run --rm web python -c "import requests;print(requests.get('https://www.google.com',timeout=15).status_code)"

# 3) 容器内访问国内数据源（应走 DIRECT）
docker compose run --rm web python -c "import requests;print(requests.get('https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&secids=1.000001&fields=f2,f3,f12,f14',timeout=15).status_code)"

# 4) 容器内访问数据库不受代理影响
docker compose exec web python -c "import db;db.init_db();print('db ok')"

# 5) 国外新闻源（消息栏国外栏）真实可达性
docker compose run --rm web python -c "import requests;print(requests.get('https://news.google.com/rss/headlines/section/topic/BUSINESS',timeout=20).status_code)"
```

第 5 条若失败 → 国外新闻源改用东财全球快讯兜底（§11 矩阵已列为备源）。

#### 11.2.5 宿主机侧实测结果（2026-12-07，已通过）

用 Python `requests`（项目真实技术栈）模拟容器生产配置（`HTTP_PROXY=FlClash` + `NO_PROXY` 国内源）：

| 数据源 | 结果 | 耗时 | 说明 |
|---|---|---|---|
| 东财 `ulist.np` 指数 | ✅ 200 | 0.23s | NO_PROXY 生效后正常 |
| 东财 `ulist.np` 全球指数（含 KOSPI `100.KS11`） | ✅ 200 | 0.03s | KOSPI 指数源确认可用 |
| 东财 `clist` 港股榜 | ✅ 200 | 0.10s | — |
| 东财 7x24 快讯 | ✅ 200 | 0.21s | 需带 `req_trace` 参数（现有代码已有） |
| 东财 F10 财务 | ✅ 200 | 0.17s | — |
| 腾讯批量行情 | ✅ 200 | 0.20s | — |
| 腾讯 K 线（qfq） | ✅ 200 | 0.25s | — |
| 同花顺热股榜 | ✅ 200 | 0.23s | — |
| **Google News RSS** | ✅ 200 | 2.40s | 国外新闻源可用 |
| **CNBC RSS** | ✅ 200 | 1.53s | 国外新闻源可用 |
| **Investing.com RSS** | ✅ 200 | 1.31s | 国外新闻源可用 |
| **BBC Business RSS** | ✅ 200 | 1.48s | 国外新闻源可用 |
| **FT RSS** | ✅ 200 | 1.92s | 国外新闻源可用 |
| ✗ Reuters RSS | ❌ SSLError | 12.2s | `feeds.reuters.com` 已失效，**需从源列表移除** |

**结论：13/14 通过。** 现有 8 个国内数据源全部健康；国外新闻源有 5 个可用。

> 对照实验：同一批国内源**直连 9/9 全通**；**经代理不加 NO_PROXY 时，东财 `ulist.np` 两个请求 ProxyError**——这是必须配 NO_PROXY 的直接证据。

#### 11.2.6 容器侧实测结果（2026-12-07，Docker 29.10.1，已通过）

环境：Docker Desktop 4.80.0 / Server 29.10.1，容器 `python:3.13-slim`，FlClash 仍为 `allow-lan: false`（仅监听 `127.0.0.1:7890`）。

**网络拓扑实测**：`host.docker.internal` → `192.168.65.254`（Docker Desktop 宿主机网关），TCP 连接 `192.168.65.254:7890` **成功** → 证明 Docker Desktop 会把该地址的请求转发到宿主机回环，**无需 allow-lan**。

| 场景 | 请求 | 结果 | 耗时 |
|---|---|---|---|
| 容器直连 | 东财 `ulist.np` 指数 | ✅ 200 | 0.19s |
| 容器直连 | 腾讯批量行情 | ✅ 200 | 0.23s |
| 容器直连 | google.com（国外） | ❌ 超时 | 12.1s（**符合预期，必须走代理**） |
| 容器经代理 | google.com | ✅ 200 | 1.47s |
| 容器经代理 | bing.com | ✅ 200 | 1.44s |
| 容器经代理 | **Google News RSS** | ✅ 200 | 3.85s |
| 容器经代理 | **CNBC RSS** | ✅ 200 | 2.51s |
| 容器经代理 | **Investing.com RSS** | ✅ 200 | 2.23s |
| 容器经代理 | **BBC Business RSS** | ✅ 200 | 2.44s |
| 容器经代理 | **FT RSS** | ✅ 200 | 4.24s |
| 容器经代理 | github api | ✅ 200 | 1.29s |
| **生产配置**（HTTP_PROXY + NO_PROXY） | 东财 `ulist.np` 指数 | ✅ 200 | 0.24s（直连） |
| **生产配置** | 东财全球指数（含 KOSPI） | ✅ 200 | 0.14s（直连） |
| **生产配置** | 腾讯行情 | ✅ 200 | 0.20s（直连） |
| **生产配置** | 东财 7x24 快讯 | ✅ 200 | 0.28s（直连） |
| **生产配置** | Google News RSS | ✅ 200 | 4.11s（代理） |
| **生产配置** | BBC Business RSS | ✅ 200 | 1.32s（代理） |
| **构建期** | `pip install requests pymysql flask`（带 `--build-arg` 代理） | ✅ 成功 | — |

**结论：容器侧 14/14 通过，代理方案完全可行，M0 无网络阻塞。**

**两个实测注意点**：

1. **偶发 SSL 握手失败**：首轮测试中容器经代理访问 `google.com` 报 `SSLV3_ALERT_HANDSHAKE_FAILURE`，复测即 200。属代理节点/链路偶发，**代码侧必须保留重试**（现有 `HTTP_RETRIES=3` + 退避已满足）。
2. **代理仅在 Docker Desktop 下免 allow-lan**：该转发依赖 Docker Desktop 的 `host.docker.internal` 机制。若迁到原生 Linux Docker 或 WSL2 内 docker，必须开 allow-lan + 防火墙放行。

#### 11.2.7 备选方案（按推荐度）

| 方案 | 说明 | 代价 |
|---|---|---|
| **A. 容器内 HTTP_PROXY（推荐）** | 即 §11.2.2；改动最小，只影响本项目容器 | 需开 allow-lan + 防火墙 |
| B. FlClash 开 TUN 模式 | 宿主机虚拟网卡接管，WSL2/Docker 流量透明走代理，容器零配置 | TUN 会接管整机流量，可能影响其他应用；需管理员权限 |
| C. pipeline 不进容器，宿主机直跑 | 宿主机已有 FlClash（系统代理/TUN），完全绕开容器网络问题 | 与"全 Docker 部署"不一致，运维两套 |
| D. 给容器单独跑一个 mihomo 实例 | 容器内自建代理，隔离性最好 | 需维护订阅配置，资源占用增加 |

**建议**：先走 A；若第 4/5 条验证反复失败，再考虑 B。

> **2026-12-07 更新**：方案 D 已实测打通并**升级为推荐方案**，见下方 §11.2.8。
> 动因：用户不希望宿主机常驻 FlClash 客户端。

#### 11.2.8 独立代理容器方案（D10，已实测打通，推荐）

**结论：可行**。用 `metacubex/mihomo` 官方镜像跑一个独立容器，加载 FlClash 现有 profile，
`web` / `worker` 通过 Docker 网络访问 `http://proxy:7890`。**FlClash 客户端可以完全关闭**。

##### 11.2.8.1 前置事实（已核实）

| 项 | 实测结果 |
|---|---|
| FlClash profile 路径 | `%APPDATA%\com.follow\clash\profiles\351244328422608896.yaml`（44887 字节，UTF-8 BOM） |
| profile 完整性 | 完整 clash 配置：`mixed-port: 7890` / `allow-lan: true` / `bind-address: '*'` / `mode: rule` / 43 个**静态** `proxies` / 4 个 `proxy-groups` / 516 条 `rules` / `dns` / `tun` |
| 是否有订阅依赖 | **无 `proxy-providers`**（节点是静态写死的），离线可用，不会因订阅失效而挂 |
| profile 里 `allow-lan` | 本来就是 `true`（FlClash 运行时在应用层覆盖为 false），容器场景正好可用 |
| 镜像 | `docker.1ms.run/metacubex/mihomo:latest`（v1.19.34，amd64/linux，143MB），已打本地 tag `mihomo:local` |
| 镜像拉取 | ❌ `docker.io` 直连超时（Docker daemon 无代理）<br>❌ `docker.m.daocloud.io` **不在白名单**<br>✅ `docker.1ms.run` 可用<br>❌ `dockerpull.org` / `docker.xuanyuan.me` 不可用 |

##### 11.2.8.2 配置改造（仅 2 处）

profile 不能原样喂给容器，必须改两处（脚本：`D:/projects/zstock-secrets/mihomo/gen_config.py`）：

| 改动 | 原因 |
|---|---|
| `tun.enable: true` → `false` | 容器内无 `/dev/net/tun`、无 `NET_ADMIN`，TUN 模式起不来 |
| `external-controller: '127.0.0.1:9090'` → `'0.0.0.0:9090'` | 容器内绑 127.0.0.1 时宿主机访问不到控制 API |

**注意**：`tun.enable` 必须关，但 `dns.enable` 保持 `true`（fake-ip 不影响 HTTP CONNECT 代理模式）。

##### 11.2.8.3 部署

文件：`deploy/proxy/docker-compose.yml`（已入库，**不含任何凭据**）

```bash
# 一次性：拉镜像 + 打本地 tag
docker pull docker.1ms.run/metacubex/mihomo:latest
docker tag docker.1ms.run/metacubex/mihomo:latest mihomo:local

# 启动 / 停止
docker compose -f deploy/proxy/docker-compose.yml up -d
docker compose -f deploy/proxy/docker-compose.yml logs -f proxy
docker compose -f deploy/proxy/docker-compose.yml down
```

`web` / `worker` 侧引用（主 compose）：

```yaml
services:
  web:
    environment:
      HTTP_PROXY:  http://proxy:7890
      HTTPS_PROXY: http://proxy:7890
      NO_PROXY:    localhost,127.0.0.1,mysql,proxy,eastmoney.com,gtimg.cn,10jqka.com.cn
    networks: [zstock_proxy_net, default]
    depends_on: [proxy]

networks:
  zstock_proxy_net:
    external: true
    name: proxy_default      # 由 deploy/proxy/docker-compose.yml 创建
```

##### 11.2.8.4 安全约束（重要）

- **profile 含节点凭据（43 个节点的 server/密码/uuid），绝不能进 git**。
  配置目录放在**仓库外** `D:/projects/zstock-secrets/mihomo/`，compose 用 bind mount 引用。
- 端口只绑 `127.0.0.1`，不对局域网暴露。
- 配置目录必须 **rw 挂载**（不能 `:ro`）—— mihomo 首次启动要往里缓存 `geoip.metadb`（实测 7.3MB，下载耗时约 25s）。

##### 11.2.8.5 实测结果（2026-12-07，Docker 29.10.1）

容器内（`--network proxy_default` + `HTTP_PROXY=http://proxy:7890`）：

| 类别 | 数据源 | 结果 |
|---|---|---|
| 国外 | Google News RSS | ✅ 200 / 133KB / 0.69s |
| 国外 | CNBC RSS | ✅ 200 / 19KB / 1.35s |
| 国外 | Investing.com RSS | ✅ 200 / 4KB / 0.67s |
| 国外 | BBC Business RSS | ✅ 200 / 40KB / 1.06s |
| 国外 | FT RSS | ✅ 200 / 7KB / 1.63s |
| 国外 | GitHub API | ✅ 200 / 0.98s |
| 国外 | pypi（构建期 `pip install`） | ✅ 200 / 49MB / 4.79s |
| 国外 | Reuters RSS | ❌ 404（已知失效，需从消息栏源列表移除） |
| 国内 | 腾讯 `qt.gtimg.cn` 行情 | ✅ 200 / 0.20s（走 DIRECT） |
| 国内 | 腾讯 `ifzq.gtimg.cn` K线 | ✅ 200 / 0.25s（走 DIRECT） |
| 国内 | 同花顺热股榜 | ✅ 200 / 48KB / 1.37s（走 DIRECT） |
| 国内 | 东财 `clist` / `ulist.np` | ⚠️ 见坑 10（IP 级限流，与代理无关） |

##### 11.2.8.6 正式复测（FlClash 已关闭，端口改回 7890，2026-12-07 17:10-17:25）

**前置动作**：FlClash.exe（PID 75708）已终止（优雅关闭无效后 `taskkill /F`）；
确认 7890 / 9090 空闲；容器 `down` 后以 `127.0.0.1:7890` / `127.0.0.1:9090` 重新 `up`。
> 注：本机 `HTTP_PROXY` 环境变量指向沙箱自有代理 `127.0.0.1:58676`，与 FlClash 无关，不受关闭影响。

**A. 宿主机 → `127.0.0.1:7890`：8/8 全通**

| 数据源 | 结果 |
|---|---|
| Google News RSS | ✅ 200 / 133KB / 0.49s |
| CNBC RSS | ✅ 200 / 19KB / 0.80s |
| Investing.com RSS | ✅ 200 / 4KB / 0.47s |
| BBC Business RSS | ✅ 200 / 34KB / 1.01s |
| FT RSS | ✅ 200 / 7KB / 1.25s |
| GitHub API | ✅ 200 / 2KB / 0.26s |
| Google 首页 | ✅ 200 / 188KB / 0.54s |
| Bing | ✅ 200 / 208KB / 0.52s |

出口 IP 实测切换：直连 `219.145.32.155`（西安电信）→ 经代理 `219.79.250.215`（香港），确认流量真实走节点。

**B. 容器内 → `proxy:7890`：国外 7/7 通，国内腾讯系 3/3 通，东财被限流**

| 类别 | 数据源 | 结果 |
|---|---|---|
| 国外 | Google News / CNBC / Investing / BBC / FT / GitHub | ✅ 全部 200，0.33-1.37s |
| 国外 | pypi（`pip install requests`） | ✅ 200 / 49MB / 5.90s |
| 国外 | Reuters RSS | ❌ 404（已知失效，从消息栏源列表移除） |
| 国内 | 腾讯 `qt.gtimg.cn` / `ifzq.gtimg.cn` | ✅ 200 / 0.23s、0.26s（DIRECT） |
| 国内 | 同花顺热股榜 | ✅ 200 / 49KB / 1.02s（DIRECT） |
| 国内 | 东财 `ulist.np` / `clist` / KOSPI | ❌ ConnectionError（**本轮第二次触发限流**，见坑 10） |

**C. 节点健康**：代理组 `BSTE.cc` → `自动选择` → `🇭🇰/香港/03/udp`（62ms）；
组内 **37/43 可用**；`故障转移` 组当前 `🇹🇼/台湾/02/`。

**D. 重启持久性**：`restart: unless-stopped`；`docker restart` 后 **64ms** 完成初始化
（`geoip.metadb` 7.3MB 已缓存，无需重新下载），healthy，端口保持 7890/9090。

**E. 国外源稳定性专项（各连续 15 次）**：Google News / BBC / CNBC **均 45/45 成功**，平均 0.13-0.89s。
但同一轮测试中曾出现 **Google News 连续 15/15 `SSLError`**（0.08s 极快失败），约 3 分钟后自行恢复，
期间 BBC / CNBC 仍 100% 正常 → **属于单源链路抖动，不是配置问题**，见坑 11。

##### 11.2.8.7 副作用与运维须知

- **FlClash 已可完全关闭**。宿主机应用改用 `127.0.0.1:7890` 即等价于"代理常驻"（当前 compose 已是此配置）。
- 容器代理只服务本项目容器；若要临时给其他容器用，把它们接入 `proxy_default` 网络即可。
- 常用命令：
  ```bash
  docker compose -f deploy/proxy/docker-compose.yml up -d      # 启动
  docker compose -f deploy/proxy/docker-compose.yml logs -f proxy
  docker compose -f deploy/proxy/docker-compose.yml down       # 停止
  curl -s http://127.0.0.1:9090/proxies                        # 查看代理组/节点
  ```
- 日志中 `global-client-fingerprint configuration is removed` 是 **mihomo v1.19 已废弃该字段**的无害告警，
  不影响功能（profile 里保留即可，无需处理）。

宿主机经 `127.0.0.1:7891` 同样全通（Google News 1.25s / GitHub 0.54s / BBC 0.80s）；
控制 API `http://127.0.0.1:9091/version` 返回 `{"meta":true,"version":"v1.19.34"}`，
代理组 `BSTE.cc` 当前选中「自动选择」，候选 45 个。

##### 11.2.8.8 早期方案的副作用记录（已被 §11.2.8.7 取代）

容器代理只服务容器。**FlClash 关闭后，宿主机浏览器等应用将不再有代理**。
若仍需宿主机代理，把 compose 的 `ports` 左值改回 `7890`，宿主机即等价于"FlClash 常驻"。
→ **已采纳**：当前 compose 已是 `127.0.0.1:7890`，宿主机与容器双向均可用（见 §11.2.8.6 实测）。

---

## 12. 非功能需求

### 12.1 性能

| 场景 | 要求 |
|---|---|
| 首页首屏 | P95 < 2s；指数/新闻/预测三接口并行，前端各自 loading，不互相阻塞 |
| 自选池刷新 | 5s 周期内完成；后端缓存 TTL 3s；单飞防击穿 |
| 股票池搜索 | 本地库 P95 < 300ms |
| 回测 | 异步；单标的 < 10s；全池 < 5min（不阻塞 Web 请求线程） |
| 外网调用 | 全局令牌桶限速（沿用 `REQUEST_INTERVAL`），单源失败不拖垮整体 |

### 12.2 可靠性

- 定时任务失败可重试，任务状态可见（§9.3）
- pipeline 增加**交易日守卫**（非交易日跳过或标记 `skipped`），避免僵尸预测污染命中率
- 回测任务失败保留错误信息，不影响其他任务
- 数据库：**仅 MySQL / InnoDB**（2.0 已移除 SQLite，见 §10.3）；新增表必须有索引

### 12.3 安全

- 沿用现有登录/会话/CSRF/安全响应头
- **所有写接口必须 CSRF + 参数校验**（自选、分组、回测、配置、任务触发）
- 修复：`_client_ip()` 无条件信任 X-Forwarded-For（登录锁定可绕过）
- 建议：SESSION_COOKIE_SECURE（若启用 HTTPS）、库内 HTML 报告改为附件/沙箱 iframe 展示
- 规则/指标保存增加 schema 校验（现有保存无校验，可写入非法值导致 pipeline 崩溃）

### 12.4 一致性与可观测

- 时间统一：界面展示北京时间，跨市场字段附带市场本地时间
- 所有行情/新闻接口返回 `fetched_at` 与 `is_stale`
- 关键动作写日志：任务执行、外网源失败、LLM 降级

### 12.5 兼容与迁移

- 现有 `/api/*` 接口保持兼容（前端渐进迁移），新增接口用新路径
- 数据迁移：历史 predictions 补 `target_date`（按 run 时间 + 交易日历推算，无法推算的标 `unknown` 并从命中率统计中排除）

---

## 13. 里程碑与验收

| 里程碑 | 内容 | 验收标准 |
|---|---|---|
| **M0 基础**（3 天） | 目录拆分（blueprints/services）、单一 schema + 迁移脚本、provider 抽象、市场时段状态机、修复 P0-1/P0-2/P0-3/P0-4/P0-5、**容器代理连通性打通（§11.2）** | 迁移脚本可重复执行；港股 PB 有值；`predictions.target_date` 有数据；周末不再产生僵尸预测；**§11.2.4 五条验证命令全部通过** |
| **M1 首页**（5 天） | IA 改造 + 默认落地首页、指数栏、消息栏（国内外 TAB + 5min 任务）、预测栏（分页 + 筛选排序 + 同花顺风格 K 线抽屉） | 直接访问 `/` 落首页；指数卡片含状态/开/收/涨跌幅且涨红跌绿；新闻两栏各 10 条带链接；预测分页可用；K 线含 MA+量+MACD/KDJ+十字光标+复权标注 |
| **M2 股票池**（6 天） | stock_master 同步、自选池（字段 + 5s 刷新 + 增删改分组）、股票池（4 市场 TAB + 热点 + 实时搜索 + 加自选）、自定义分组 | 自选增删改分组闭环；5s 刷新在交易时段生效、非交易时段降频；搜索 P95 < 300ms；KOSPI 明确提示受限 |
| **M3 回测管理**（6 天） | 指标管理（参数 + 版本 + 校验）、回测异步任务 + 持久化、任务列表/详情、横向对比（表 + 曲线 + 差异归因）、预测对账页签 | 回测结果可回溯且可复现；≥5 组对比可用；重跑同参数结果一致；回测不阻塞行情刷新 |
| **M4 配置与收尾**（4 天） | 配置管理（模型 + 系统 + 任务状态）、报告池迁移、接口兼容清理、文档更新 | 所有写接口有 CSRF+校验；任务状态可见可重跑；文档与实现一致 |

**总计约 24 人日**（单人估算，不含测试与联调缓冲）。

---

## 14. 待确认清单（Open Questions）

### 14.1 已关闭（用户 2026-12-07 确认）

| # | 问题 | 结论 |
|---|---|---|
| Q1 | 43 项规则阈值归属 | **指标管理**（D5） |
| Q2 | 预测命中率对账归属 | **回测管理**（D6） |
| Q3 | KOSPI 个股 | **接受"仅指数 + 手动添加"**（D7） |
| Q4 | 国外新闻源网络 | **Docker 无法直连，走宿主机 FlClash 代理**（D9，方案见 §11.2） |
| Q6 | 自选多分组 | **允许多个分组**（D8，数据模型已改为多对多） |

### 14.2 仍待确认

| # | 问题 | 我的建议 | 影响 |
|---|---|---|---|
| Q5 | 指数栏"前 1 交易日开/收"是否需要指数日线落库？ | 需要（否则休市时拿不到开盘价） | 数据量与任务 |
| Q7 | 自选池是否需要价格提醒/涨跌幅排序/列自定义？ | 本期做排序；提醒与列自定义列二期 | 范围 |
| Q8 | 报告池具体优化项？ | 待你提出后再排 | 范围 |
| Q9 | 回测是否需要参数网格寻优（多参数组合批量跑）？ | 二期（本期先支持手动多组对比） | 范围 |
| Q10 | 美股个股快照/K线用腾讯 us 前缀是否可行？ | ✅ **已关闭（2026-12-10，§6.3.3）**：**快照可行但布局独立**（PB=f[51]、股息率=f[52]，与 A股 f[46]/港股 f[58] 均不同，须按市场分支解析）；**K 线不可行**——腾讯 us 四通道退化仅回 2 根，已改用**东财 push2his**（`secid=105/106/107.<code>`，必须 `beg=0&end=20500101`，`lmt` 被忽略返全量需上层截断）。symbol 必须裸代码 `usAAPL`，`usAAPL.OQ`/`usBRKB` 一律 `pv_none_match`；类别股写 `usBRK.B` | — |
| Q11 | 定时任务放容器内（APScheduler）还是宿主机 cron？ | 容器内 worker 服务（与 Web 分离），本地 Docker 更省事 | 部署 |
| Q12 | 是否需要"预测栏"展示历史期切换？ | 需要（复用 `/api/runs`） | 交互 |
| Q13 | 数据保留策略（回测 500 次、新闻 7 天）是否可接受？ | 可接受，配置化 | 容量 |
| Q14 | 是否需要移动端适配？ | 本期仅桌面（antd 桌面布局）；移动端二期 | 前端 |
| Q15 | FlClash 开启 allow-lan 后，容器能否正常访问 `host.docker.internal:7890`？ | ✅ **已关闭**：容器侧实测 14/14 通过（§11.2.6），且**无需开 allow-lan**（Docker Desktop 转发机制） | — |
| Q16 | 是否接受在 FlClash 规则中为东财/腾讯域名加 DIRECT 规则？ | ✅ **已关闭**：用 `NO_PROXY` 解决（已实测有效），FlClash 规则可作双保险 | — |

---

## 15. 附录：现有代码复用映射

| 现有资产 | 2.0 处置 |
|---|---|
| `analysis.py`（三层打分/情绪/大盘） | **原样复用**；仅修 `_band` labels 耦合、情绪计分口径、硬编码阈值入配置 |
| `backtest.py`（引擎 + 策略 + 全池） | **原样复用**；新增持久化与异步封装；修 `profit_factor=inf` |
| `indicators.py` | **原样复用**；前端 K 线直接用 `compute_series` |
| `scrapers.py` | **已拆（2026-12-07）**：改为废弃兼容垫片（`from services.providers import *` + `DeprecationWarning`）；实现拆到 `services/providers/`（`base.py` 熔断/限速/TTL 缓存+singleflight/`first_ok` 降级；`eastmoney.py` / `tencent.py` / `ths.py` / `rss.py` / `pool.py`）。**已修 P0-2 港股 PB**（腾讯 A股 f[46] / 港股 f[58]，东财 f167 交叉验证 5/5 一致）；东财失败自动降级腾讯；RSS **源级隔离**（返回 `failed_sources`，单源失败不清空整栏）。**美股已落地（2026-12-10，§6.3.3）**：快照走腾讯独立布局 + 三市场单位分支，K 线走东财 push2his；KOSPI 个股仍待数据源 |
| `db.py` | 保留函数式风格；新增表与 DAO；**改为读 `deploy/schema/schema_2_0.sql`，删除 `SCHEMA_MYSQL`/`SCHEMA_SQLITE`/`_q()`/各写入函数双分支**；批量写 |
| `report_gen.py` | **原样复用**（报告池） |
| `llm.py` | 研判逻辑原样复用；**已新增调用埋点**（`_chat` 记实测耗时/成败/HTTP 码，`mark_used` 标结论采用，`last_error()` 供降级原因）→ `llm_calls` 表 |
| `config.py` | 扩展系统配置；规则校验；`load_rules` 加 mtime 缓存 |
| `run_pipeline.py` | 增加交易日守卫、`target_date`、失败断点；迁入 worker |
| `webapp.py` | **已拆（2026-12-07）**：入口仅保留 `app = create_app()`；路由拆到 `app/blueprints/*`（auth/home/predictions/reports/stock/backtest/settings/system）；横切逻辑（登录/CSRF/限流/安全头/前缀中间件）在 `app/security.py`；应用工厂在 `app/__init__.py`。**路由路径零改动**，前端无需改 |
| `build/src/main.js` | 按页面拆分模块（工程化暂缓，但**新增页面必须独立文件**，避免单文件继续膨胀） |
| `templates/*.html` | 死代码，删除 |
| 现有 ECharts K 线组件 | 升级为同花顺风格多副图 + 十字联动后复用 |
