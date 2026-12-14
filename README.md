# Zstock · A股/港股预测分析平台（含美股行情底座）

每日自动抓取 **TOP100 热点 A 股 / 港股**，用三层框架（基本面 → 估值 → 技术面）交叉验证，输出**次一交易日**市场预测，支持回测对账与规则可视化调参。
**美股为行情底座**（全量主数据 + 快照 + K 线 + 自选），**不参与每日预测流水线**，无预测记录时如实标注缺口、不估算评分。

> **免责声明**：本项目输出内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。

## 功能总览

| 模块 | 说明 |
|---|---|
| **热股池** | A股：东财人气榜 TOP100 ∪ 同花顺热股榜 TOP100；港股：东财成交额榜 TOP100 ∪ 涨幅榜 TOP50（热度代理口径，已如实标注）。按代码去重、合并来源、标注抓取时间 |
| **消息面** | 东财 7x24 快讯，窗口 = 当日 00:00 至执行时点；关键词规则打情绪分（透明可复核） |
| **大盘预测** | 指数趋势（MA20/60、5/20 日涨幅）+ 市场广度（涨跌家数）+ 消息面情绪 → 偏多 / 震荡 / 偏空，附影响因素与风险提示 |
| **个股预测** | 三层框架逐级交叉验证：基本面（值不值得买）→ 估值（贵不贵）→ 技术面（相对时机）。输出方向、置信度、依据；数据缺失只标缺口，**不估算填充** |
| **回测对账** | 预测结果落库，下次运行自动回填实际涨跌与命中率（按方向 / 置信度 / 市场统计） |
| **规则配置** | 43 项阈值可视化可调，Web 保存即生效（历史报告不变） |
| **LLM 研判** | 可插拔（OpenAI 兼容：DeepSeek / Mimo 等），未配置自动降级为规则叙事；**调用统计**（最近调用/成功率/采用率/平均耗时，真实埋点落库）+ **首页与报告标注本期引擎来源**（LLM·模型名 / 确定性规则+降级原因 / 未记录） |
| **首页（2.0）** | 指数栏（19 个全球指数，含市场状态/今开/昨收/行情时点，交易中 10s 自动刷新）/ 消息栏（国内 · 国外 TOP10，5 分钟拉取 + 标题归一化去重）/ 预测栏（服务端分页 + 筛选排序 + K 线抽屉，行内**「加自选」**直接弹分组多选） |
| **股票池底座（2.0）** | `stock_master` 全量主数据：**A 股 5935 / 港股 2932 / 美股 13907** 每日 08:00 同步（在市 5580 / 2687 / 12946）；支持代码 / 名称 / 拼音首字母 / 行业四路本地搜索（实测 46–85ms），新闻/停牌/退市状态如实区分；**韩国 KOSPI 仅指数**（`market_limit` 如实标注、total=0 不造数，同步按钮禁用） |
| **美股行情底座（2.0，§6.3）** | 腾讯 us 独立字段布局快照 + **东财 push2his K 线**（日/周/月原生周期、AAPL 全历史 10648 根）；三市场量/额/市值单位分别解析；**不纳入每日预测**，个股页 `predicted=false` 回落主数据+快照并标注缺口 |
| **自选池（2.0）** | 自选 + 自定义分组（D8 多对多，一个标的可属多组）；腾讯批量快照盘中 5s / 非盘中 30s 刷新，失败降级上一份快照；24 列行情（52 周高低为**前复权口径**，A 股取东财 f174/f175，缺口如实标 —）；行内备注 / 批量分组操作 / 预测联动 / K线抽屉 |
| **异步回测（2.0）** | 建任务 → `worker` 消费 → 结果持久化（`bt_metrics`/`bt_equity`/`bt_trades`/`bt_per_stock`）→ 轮询 / 横向对比。参数快照与曲线留库可复现，进度真实回写（全池按标的推进），worker 崩溃启动自愈 |
| **任务状态（2.0，M4）** | `#/settings/tasks` 页面：执行记录（任务名/开始时间/四态状态/耗时/错误摘要全文）+ 回测队列计数 + 白名单手动重跑（固定 argv，5 分钟限流、倒计时禁用、错误如实提示）。API `GET /api/tasks`、`POST /api/tasks/<name>/run` |
| **系统配置（2.0，M4）** | 设置页可改：指数/自选刷新间隔、新闻拉取间隔与保留天数、回测任务保留条数、四路数据源开关（东财/腾讯/同花顺/国外 RSS）。**保存即时生效无需重启**；cron 类调度时间只读展示（宿主机 crontab 管理，不做假可写） |
| **报告池（2.0，M4）** | `#/reports`（旧 `#/runs` 兼容）：列表补样本数 / **命中率** / 大盘判断列，四项概览 + 「仅看已对账」筛选；**未对账显示「未对账」不假报 0%，分母是已对账数，整体命中率按条加权**；与首页预测栏双向期号联动 |
| **回测管理（2.0，M5）** | `#/backtest` 双页签（回测任务 / 预测对账），`#/backtest/accuracy` 与旧 `#/accuracy` **三入口归一**；**对比组落库可复现**（`bt_compare_groups`，重名 409、失效成员标 `missing` 不静默丢组）；2–5 组对比按指标**排名**、最优行高亮（回撤按绝对值最小判优）、双 Y 轴可切**对数坐标（累计净值倍数）**；回测区间由曲线**反推实际数据区间**并双端提示 |
| **稳定性与性能（2.0，M5）** | 首屏冷启动 **5.35s → 0.36s**（gunicorn 回收阈值 + 按 host 限速 + 指数请求合并）；定时任务 6 项**容器内调度**（宿主 crontab 只做清理）；结算解耦为独立任务；指数休市/数据源全挂时用 `index_daily` 兜底（19/19 指数 / 4,750 行），缺数据归一 `None` **不填 0**；熔断指数退避 600s 起、×2、封顶 3600s，熔断期对东财请求数 **0** |
| **Web 平台** | 首页 / **股票池（热门·全部 TAB + 四路搜索 + 手动同步 + K线抽屉）** / 报告中心 / 个股工作台（K 线四面板：蜡烛+量+MACD·KDJ·RSI 可切换，日/周/月）/ **回测管理（任务·进度轮询·详情·2–5 组对比视图·预测对账页签）** / 规则与研判 |
| **价值投资分析（新增）** | 侧栏 `#/value` 双页签：**① 烟蒂股榜单**——每日 22:30 定时全市场扫描 A 股/港股（连续 ≥10 年现金分红 + 股息率 >3% + 毛利/净利同行前 1/3，金融分组改用加权 ROE），达标股全部入榜不截断，支持历史期次、分组筛选、明细抽屉（分红流水）、CSV 导出、一键转深度分析；**② 单只深度分析**——选股（代码/名称搜索）→ 东财 F10 近十年三大报表 + 分红 + 主营构成 + 行情/K线 → 按「凡人资本分析」技能输出四层框架（基本面/估值/技术面/投资大师视角）+ 六张数据表与前瞻推演；LLM 未配置时降级为确定性数据底稿；港股/美股仅行情/K线，财务缺口如实标 N/A |

## 快速开始

### Docker（推荐，生产同款）

```bash
# 1. 生成凭据并启动（web + mysql）
bash deploy/install-docker.sh

# 2. 手动跑一期
docker compose exec web python run_pipeline.py

# 3. 打开 http://127.0.0.1:8501
```

> `zstock-mysql` 是基于本地已存在的 `mysql:8.0` 构建的（只做一件事：把 `deploy/mysql-tuning.cnf`
> COPY 进镜像）。不用 bind mount 是因为挂载出来的文件权限是 0777，mysqld 会
> `[Warning] World-writable config file ... is ignored` 静默跳过整份配置——时区、内存、
> 连接数全都不生效，且不报错。服务器上没有基础镜像时先 `docker pull mysql:8.0`。
> 改了 cnf 需要 `docker compose build mysql && docker compose up -d mysql`。

### 本地开发（需要 MySQL）

```bash
python3.11 -m venv venv
./venv/bin/pip install -r requirements.txt

# 先起一个 MySQL（2.0 起只支持 MySQL，无 SQLite 兜底）
docker run -d --name zstock-mysql -e MYSQL_ROOT_PASSWORD=root \
  -e MYSQL_DATABASE=zstock -e MYSQL_USER=zstock -e MYSQL_PASSWORD=zstock \
  -p 13307:3306 mysql:8.0.41

export DB_HOST=127.0.0.1 DB_PORT=13307 DB_USER=zstock DB_PASSWORD=zstock DB_NAME=zstock
export SF_ADMIN_PASSWORD=你的登录口令
./venv/bin/python run_pipeline.py
SF_URL_PREFIX= ./venv/bin/python webapp.py
```

> `DB_HOST` 未设置时**直接报错**，不会静默降级（避免"本地能跑、生产炸"）。
> 生产部署见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

## 系统架构

```
┌─────────────────────────────────────────────────────────┐
│  cron 每日 22:00（Asia/Shanghai）                        │
│    docker compose exec web python run_pipeline.py       │
│      ① 热股池   东财人气 + 同花顺热股 + 港股代理          │
│      ② 行情     腾讯批量快照（价/PE/PB）                  │
│      ③ 明细     K线(前复权分析+后复权落库) + 东财F10财务  │
│      ④ 消息面   东财7x24 + 关键词情绪分                   │
│      ⑤ 大盘     指数趋势+广度+情绪 → 规则/LLM 研判        │
│      ⑥ 回测     往期预测 vs 当前价 → 命中率回填           │
│      ⑦ 产出     报告 HTML + 结构化数据 → MySQL           │
└─────────────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────┐
│  Docker Compose                                          │
│  ┌──────────────────┐    ┌───────────────────────────┐  │
│  │ zstock-web        │    │ zstock-mysql (mysql:8.0)  │  │
│  │ Flask + gunicorn  │───▶│ 数据 + 报告统一入库        │  │
│  │ 127.0.0.1:8501    │    │ utf8mb4，低内存调优        │  │
│  │ TZ=Asia/Shanghai  │    │ 时区钉 +08:00             │  │
│  └──────────────────┘    └───────────────────────────┘  │
│            ↑  nginx 反代 /forecast/                      │
└─────────────────────────────────────────────────────────┘
```

## 目录结构

```
Zstock/
├── Dockerfile              # python:3.11-slim + gunicorn
├── docker-compose.yml      # web + worker + mysql 编排（低内存调优）
├── config.py               # 配置：路径/鉴权/抓取参数/43 项规则默认值/凭据校验
├── scrapers.py             # 热股池、行情、K线、财务、消息面、指数广度
├── indicators.py           # MA / MACD / RSI / KDJ（标量 + 序列版；参数化，默认口径不变）
├── indicator_params.py     # 指标参数注册表：technical 11 项 / rule 43 项的定义+校验（单一源）
├── backtest.py             # 策略回测器（纯 Python）：资金曲线/回撤/胜率/夏普 + CLI
├── analysis.py             # 三层打分 + 交叉验证 + 大盘预测 + 消息情绪
├── llm.py                  # LLM 研判（OpenAI 兼容，可降级）
├── db.py                   # 数据层：MySQL（2.0 起仅 MySQL，SQLite 后端已移除）
├── report_gen.py           # HTML 报告生成（无 JS、内联样式、涨红跌绿）
├── webapp.py               # Flask 平台入口（仅 app = create_app()）
├── worker.py               # 异步回测 worker（消费 bt_runs 队列；--once / --max-jobs / --interval）
├── run_pipeline.py         # cron 主入口
├── app/                    # 应用工厂 + blueprints（auth/home/news/predictions/reports/stock/pool/watchlist/backtest/indicators/settings/system）
├── services/               # 服务层
│   ├── providers/          #   数据源（东财/腾讯/同花顺/RSS）+ 熔断/TTL/降级基础设施
│   ├── backtest_runner.py  #   回测执行器（只算不写；single/pool 共用一套指标口径）
│   ├── session.py          #   市场交易时段状态机（10 市场 / 跨时区 / 日历降级）
│   ├── holidays.py         #   法定假期表（A 股 / 港股分表，2026-2027，标注官方来源）
│   ├── pinyin.py           #   汉字→拼音首字母（GB2312 分段，零依赖，股票池搜索用）
│   ├── indices.py          #   指数栏：指数快照 × 时段状态 → 前端卡片字段
│   ├── news.py             #   消息栏：国内外拉取 / 归一化 / 去重 / TOP10 / 落库
│   ├── watchlist_quotes.py #   自选池行情装配：腾讯批量快照 + 5s/30s 时段降频 + stale 降级；
│   │                       #   口径三分：价格=快照 / 量比与涨幅=库内 hfq 比值 / 52周=前复权（东财）
│   └── klines.py           #   K 线周期聚合（日 → 周 / 月）
├── build/                  # 前端构建（Vue 3 + ant-design-vue + ECharts，esbuild 打包）
│   ├── src/main.js         #   入口：引依赖 + createApp + 全局注册（预编译模板，CSP 友好）
│   ├── src/app.js          #   根组件：按 hash 切「登录页 / 布局内页面」
│   ├── src/router.js       #   唯一一份 URL ↔ 页面映射（parseRoute + pageMap）
│   ├── src/core/           #   api 客户端 / 格式化口径 / 回测元数据 / echarts 按需注册
│   ├── src/layout/         #   登录页、侧栏布局（菜单、面包屑、改密）
│   ├── src/components/     #   跨页共用：K 线面板、加自选弹窗
│   ├── src/pages/          #   一页一文件（home/reports/pool/backtest*/indicators/settings/tasks）
│   ├── _archive/           #   拆分前单文件留档，不参与构建
│   └── test/render-smoke.js#   jsdom 渲染冒烟（抓白屏类运行时错误）
├── static/                 # 构建产物（bundle.js / bundle.css）与 index.html
├── deploy/
│   ├── install-docker.sh           # Docker 一键部署
│   ├── backfill_klines.py          # K 线历史回补（后复权，量化底座）
│   ├── sync_calendar.py            # 交易日历同步（指数日线反推历史 + 工作日减假期推未来）
│   ├── sync_stock_master.py        # 全量个股主数据同步（东财 clist 分页 + 热度标记 + 拼音/ST）
│   ├── migrate_2_0.py              # 2.0 schema 幂等迁移（唯一 schema 源 deploy/schema/schema_2_0.sql）
│   ├── proxy/                      # 独立 mihomo 代理容器（容器访问国外新闻源）
│   ├── mysql-tuning.cnf            # MySQL 低内存调优 + 时区（由 deploy/mysql/Dockerfile 打进镜像）
│   ├── mysql/Dockerfile            # 构建 zstock-mysql 镜像（cnf 必须 COPY，bind mount 会因 0777 被忽略）
│   ├── nginx-forecast.conf         # 反代片段
│   └── test/                       # 验收脚本（verify_*.py，逐模块可独立运行）├── docs/                   # PRD / 部署指南 / 规则调参指南
└── data/                   # 运行时（规则/LLM 配置、文件副本，不入库）
```

## 配置

### 环境变量（凭据，**代码不落任何真实密钥**）

| 变量 | 必填 | 说明 |
|---|---|---|
| `SF_ADMIN_PASSWORD` | 首次部署 | **仅用于首次建库时播种账号**（库内 `users` 表是唯一权威）。库里已有账号时改这个变量**不生效**——请走改密接口。少于 8 位会被拒绝播种 |
| `SF_ADMIN_USER` | 可选 | 播种时的账号名，默认 `admin` |
| `SF_SECRET_KEY` | 可选 | 会话签名密钥。缺省时自动生成并持久化到 `data/secret_key.txt` |
| `SF_URL_PREFIX` | 可选 | 反代子路径前缀，生产 `/forecast`。**直连 8501 调试必须置空**——非空时 session cookie path 变成 `/forecast/`，路由却在 `/api/...`，浏览器登录后所有接口 401 |
| `SF_NEWS_SCHEDULER` | 可选 | `1` 开启消息栏 5 分钟常驻拉取线程（compose 默认开）；`0` 退化为"访问时按 TTL 补拉" |
| `TZ` | 可选 | 容器时区，默认 `Asia/Shanghai`。业务时间统一走 `config.now_bj()`，此变量只影响日志/cron 观感 |
| `DB_HOST` | **必填** | MySQL 主机。**未设置直接报错**（2.0 已移除 SQLite 后端） |
| `DB_PORT` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` | 视情况 | MySQL 连接参数 |
| `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL` | 可选 | LLM 研判，不配置则降级为规则叙事 |

生产用项目根目录 `.env`（Docker Compose 自动加载，**已 gitignore，权限 600**），由 `install-docker.sh` 生成。

### 数据持久化

**生产（Docker + MySQL）**：结构化数据 + 报告 HTML 全部入 MySQL（`zstock` 库），`mysqldump` 一条命令即完整备份：

```bash
docker compose exec -T mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" zstock' > backup.sql
```

| 表 | 内容 |
|---|---|
| `runs` | 每期运行元数据（大盘判断、消息窗口、样本数） |
| `reports` | 报告 HTML + JSON 全文 |
| `predictions` | 个股预测（方向/置信度/三层得分/回测结果） |
| `quotes_snap` | 行情快照（价/PE/PB/均线/RSI） |
| `pool_items` | 热股池（来源、排名、抓取时间） |
| `news_items` | 消息面快讯 |
| `klines` | 日线历史（**后复权** OHLCV，量化回测底座，逐日积累） |
| `users` | 登录账号（`password_hash` 存 PBKDF2-SHA256，含独立 salt；无明文列） |
| `bt_runs` / `bt_metrics` / `bt_equity` / `bt_trades` / `bt_per_stock` | 异步回测任务、绩效、净值曲线、交易明细、分标的结果 |
| `task_logs` | 任务执行记录（pipeline / 回测 worker 心跳 / 消息栏抓取） |

**K 线历史（量化底座）**：`klines` 表按 `code+market+date` 幂等积累全量日线，口径为**后复权（hfq）**——后复权历史值不随新增除权事件变动，适合长期落库；（前复权会在每次除权后整体重算，落库会产生新旧口径混杂，故不存前复权）。每日 pipeline 自动增量落库（每只标的 250 根滚动窗口），存量历史用回补脚本一次挖齐：

```bash
# 回补 pool_items 出现过的全部标的（默认 2020-01-01 起，幂等可重复执行）
docker compose exec web python deploy/backfill_klines.py

# 指定标的/起始日/冒烟测试
docker compose exec web python deploy/backfill_klines.py --codes 600519.SH,00700.HK --since 2023-01-01
docker compose exec web python deploy/backfill_klines.py --list    # 查看覆盖情况
```

**策略回测**：`backtest.py` 把 K 线 + 持仓序列跑成绩效报告（纯 Python，无额外依赖）。执行口径防未来函数——t 日收盘信号、**t+1 日开盘**成交，佣金双边 + 卖出印花税 + 滑点可调：

```bash
# 双均线策略（内置 ma / rsi / pred 三种）
docker compose exec web python backtest.py --code 600519.SH --strategy ma --fast 5 --slow 20

# 三层预测跟随：持有最近一次"看涨"预测（次日起生效），直接检验预测框架赚不赚钱
docker compose exec web python backtest.py --code 600519.SH --strategy pred

# 全池批量回测：等权组合 + 分标的超额 + 分方向前瞻收益（需 predictions 数据积累）
docker compose exec web python backtest.py --pool

# 风控与加权：--stop-loss 8 = 入场价下方 8% 止损（止损后信号转空前不再入场）
# --weighted = 附带置信度加权组合（看涨标的按 高/中/低 加权，日频调仓含费用）
docker compose exec web python backtest.py --pool --weighted --stop-loss 8

# Web「回测与准确率」页同样提供：全池一键回测（资金曲线对比图）+ 单标的策略回测表单

# 每周策略绩效体检：含置信度加权，JSON 存档 data/checks/ + 单行健康摘要
docker compose exec web python deploy/weekly_check.py --stop-loss 8
# cron（每周一 08:00）：
# 0 8 * * 1 cd /var/www/stock-forecast && docker compose exec -T web python deploy/weekly_check.py >> /var/log/pool-check.log 2>&1

# 输出：累计/年化收益、最大回撤、夏普、胜率、盈亏比、买入持有基准对比、交易明细
# --json 报告.json 另存完整报告（含资金曲线）；--since 限定区间
```

> 回测口径：全仓进出、只做多（A 股做空受限）；数据为**后复权**，收益跨除权日正确。
> 任何回测结果不代表未来表现——热股池本身是"热度榜"，存在选择偏差。

### 异步回测（2.0，M3）

同步接口算完就随进程内存消失，跑过的参数无法复现、无法横向对比。2.0 改为**任务队列**。
Web 端入口：侧栏「回测与准确率」→ 任务列表（`#/backtest`）→ 新建 / 详情（`#/bt/<id>`）/ 勾选 2–5 个成功任务对比（`#/bt/compare/<ids>`）；
命中率对账是同一页的第二个页签（`#/backtest/accuracy`，旧书签 `#/accuracy` 仍可访问）。
前端构建：`cd build && npm run build`，
渲染冒烟：`node build/test/render-smoke.js`（首页）+ `node build/test/render-smoke-m2m3.js`（股票池/回测任务/详情/对比）+ `node build/test/render-smoke-indicators.js`（指标管理/版本绑定）+ `node build/test/render-smoke-watchlist.js`（自选池/分组/加自选/52周口径与来源 tooltip）。

```bash
# worker 由 compose 常驻（zstock-worker）；手动调试也可前台跑
docker compose logs -f worker                  # 看接手/完成/失败日志
docker compose exec -T web python worker.py --once        # 把当前待办跑完就退出（CI 用）
docker compose exec -T web python worker.py --max-jobs 3 --interval 2
```

```bash
# 建任务（single：单标的策略；pool：全池预测跟随）
curl -X POST localhost:8501/api/backtest/runs -b ck.txt \
  -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"type":"single","code":"600519","market":"SH","strategy":"ma","params":{"fast":5,"slow":20}}'

curl -X POST localhost:8501/api/backtest/runs -b ck.txt \
  -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"type":"pool","name":"全池 pred 跟随"}'

curl -b ck.txt localhost:8501/api/backtest/runs/12        # 轮询：pending → running(带 progress) → succeeded
curl -b ck.txt localhost:8501/api/backtest/runs/12/equity # 曲线（含基准）
```

- 队列用 MySQL 表：`SELECT … FOR UPDATE SKIP LOCKED` 保证多 worker 不抢同一条任务
- **进度真实回写**：全池回测按标的推进 10–85%，节流写库（每 2% 或 5 秒）
- **崩溃自愈**：worker 启动时把 `running` 超时（默认 30 分钟）的任务重新排队
- `MAX_ACTIVE_RUNS=5`：worker 单并发消费，堆太多只会让用户等更久、OOM 风险翻倍

> **两个必须知道的口径**（早期版本会给出错误结论，已修）：
> 1. 预测只积累了一天时，所有信号都落在最后一根 K 线上——第 t 根生效、第 t+1 根开盘成交，
>    于是**一次成交都不会发生**，指标全是 0。此时任务会**明确报错**而不是报成"成功 / 收益 0%"。
> 2. 全池等权组合**只按「有可成交信号」的标的分配资金**。否则 279 只里 274 只僵尸标的
>    各占 1/279 空转，组合收益被稀释到 0.01%，看不出策略好坏。
>    `bt_per_stock.n_signals` 与 `n_preds` 的差值就是无效信号数。

**本地开发（SQLite）**：未设 `DB_HOST` 时用 `data/forecast.db`，结构一致。

### 自选池与自定义分组（2.0，M2）

入口：**侧栏「股票池」→ 三 TAB**（股票池 `#/pool` / 自选池 `#/pool/watch` / 自定义分组 `#/pool/groups`）。
股票池行内与个股详情页均有「加自选」弹窗（D8：一个标的可属多个分组，重复添加幂等合并分组）。

- **刷新节奏（PRD §6.2.3）**：腾讯批量快照 50 只/批，盘中 5s 轮询（轻量接口只回 16 个价格类字段），
  非交易时段自动降频 30s；外网失败返回上一份快照并标黄「行情降级」，不置空不假数
- **分组兜底规则**：删组只解除关联、不删自选记录；移出后无组的标的自动回落默认分组；默认组不可删
- **字段口径（三分，前端已标注）**：
  - 实时价格类 = 腾讯快照（不复权现价）
  - 量比(5/20)、5/20 日涨幅 = 库内后复权日线的**比值**（复权无关），T-1 口径
  - **52 周高/低/位置 = 前复权**（与现价可比）：港/美股取腾讯快照，A 股取东财单只详情
    f174/f175（10min 缓存）；悬停单元格可见来源。**取不到显示 —，绝不拿库内后复权值顶替**
    （库内 K 线全为后复权，与现价不可比，换算因子分段变化、实测误差可达 12.5%）
  - 涨速无可靠免费数据源，恒为 —（如实标缺口）

### 数据源限流治理（2.0，P2-2）

东财 push2 是 **IP 级**限流：触发后整个域名 0.1s 内掐断（`RemoteDisconnected`）。处理原则是
**少发请求、别撞门**，而不是失败后重发：

- **熔断指数退避**：按 host 三态熔断（closed/open/half_open）。首次打开冷却 600s，
  连续打开 **×2** 退避、封顶 3600s，一次成功即清零。旧实现固定 120s，等于每两分钟准时
  去敲 5 次「报到」，反而不断刷新对端的封禁窗口
- **熔断中零请求**：指数/成交额/涨跌家数在熔断期直接跳过（`breaker.peek()` 只读，不消耗试探名额），
  不再让注定失败的请求排进首页链路
- **降级链重排**：指数**腾讯为主、东财为辅**（`qt.gtimg.cn` 无限流问题，偶尔吐 0 已由 `_px()` 归一 +
  `index_daily` 兜底）；东财只补腾讯覆盖不到的名字（科创50/沪深300/纳斯达克100/亚太/德法）
- **批量 + 短超时**：一次刷新腾讯 1 个请求、东财 1 个补缺请求（原先是 5+6=11 个），
  指数类请求超时 6s、不重试（`INDEX_HTTP_TIMEOUT`），等不到就让日线兜底并标 `is_stale`
- **按 host 限速**：请求间隔按 host 各自计算（限流是对端策略），东财与腾讯互不排队；
  实测首页指数冷启动 1.7s → **0.4s**，东财被限流期间 19 张卡片仍全量有价、零 0 值
- **`NO_PROXY` 直连**：国内三域（eastmoney / gtimg / 10jqka）绕开代理走直连，
  境外 RSS 才走代理——不能让国内源共用代理出口 IP，那会把封禁面放大到整个代理

### 指标管理（2.0，M3 硬依赖）

两组参数的完整编辑 / 版本 / 回滚入口：**侧栏「回测与准确率」→「指标管理」**（`#/backtest/indicators`）。

- **technical**（11 项）：均线周期列表、MACD(12/26/9)、RSI(14)、KDJ(9/3/3)、量比(5/20)、52周窗口
- **rule**（43 项）：三层权重与方向 / 基本面 / 估值 / 技术面 / 大盘 / 回测阈值

每次保存生成**不可变版本快照**（`indicator_versions`，记录修改人/时间/备注），同组仅一条生效；
回滚=把旧版本重新置为生效，历史链完整。校验统一走 `indicator_params.validate_params`：
权重和=1、阈值单调性（dir_bull>dir_bear 等 13 组）、类型区间、分档降序——Web 保存、设置页、
回测绑定共用同一套规则，不允许旁路。

**与回测的关系（可复现的关键）**：新建回测可选「指标参数版本」（默认当前生效版本）；
创建时刻把 technical+rule 完整参数冻结进 `bt_runs.indicator_snapshot_json`，执行期用快照参数——
**后续改参、回滚都不影响历史任务重跑结果**（验收脚本逐点比对 metrics+equity+trades）。
规则权威源在库（`config.load_rules()` 优先读 active 版本），`data/rules_config.json` 仅作无库兜底镜像。

### 系统配置（2.0，M4，PRD §9.2）

入口：**侧栏「规则与研判」→ 系统配置卡片**（`#/settings`），API `GET/POST /api/settings/system`（POST 带 CSRF）。

| 配置项 | 默认 | 合法区间 | 生效链路 |
|---|---|---|---|
| 指数刷新(秒) | 10 | 5–300 | `/api/market/indices` 的 `refresh_interval`（仅交易时段；全休市恒 0） |
| 自选刷新(秒) | 5 | 3–300 | `/api/watchlist`、`/api/watchlist/quotes`、分组端点的 `next_refresh_sec`；行情缓存 TTL 联动 `min(3, 间隔-2)` |
| 新闻拉取(秒) | 300 | 60–3600 | 调度线程 sleep、collect 新鲜度门槛、面板 `refetch_seconds`/`next_fetch_at` |
| 新闻保留(天) | 7 | 1–90 | 每次采集后 `cleanup_bar_news` |
| 回测保留(条) | 500 | 10–10000 | worker 完成任务后修剪**终态**任务（pending/running 永不删，子表 CASCADE） |
| 数据源开关 | 四源全开 | 布尔 | provider 出口 `source_gate` 短路：摘除源不发外网、不重试、**不计熔断**，走既有降级链并如实标缺口 |

- 存储：`data/app_config.json` 的 `system` 节（与 `llm` 节同文件互不覆盖）；每次现读文件，
  **Web 保存后下一轮请求/调度即生效，无需重启**。坏文件/越界值回落默认，服务不因此起不来。
- 校验：部分保存语义（只校验提交的键）；越界/类型错/未知源/未知配置项 → 422 + 逐项 errors。
- **cron 类时间（主数据同步 08:00 / pipeline 22:00 / 日历周日 08:15）只读展示**：
  由宿主机 crontab 管理（`install-docker.sh` 写入），容器内改不了宿主机调度，页面不提供编辑以免给出假能力。

### 任务状态（2.0，M4，PRD §9.3）

入口：**侧栏「规则与研判」→ 系统配置卡片 → 任务状态**（`#/settings/tasks`），
API `GET /api/tasks`、`POST /api/tasks/<name>/run`（POST 带 CSRF）。

- **执行记录**：任务名（中文标签 + 原始名）/ 开始时间 / 状态 / 耗时 / 结束时间 / 输出与错误摘要。
  状态四态 `running`·`succeeded`·`failed`·`skipped`（跳过也如实展示原因，如「今日均休市」）；
  摘要超 60 字截断，点击弹窗看完整输出（保留 1500 字）；耗时 ≥60s 换算分钟，执行中显示「进行中」。
  支持按任务名筛选与 30/50/100/200 条数切换；有执行中任务时 5 秒自动刷新，否则停轮询。
- **回测队列概览**：`bt_runs` 按状态的真实计数（排队/执行中/成功/失败），一键跳回测管理。
- **手动重跑（白名单四项）**：

| 任务 | 说明 | 执行方式 | 返回 |
|---|---|---|---|
| `run_pipeline` | 重跑当日三层分析与预测入库 | 后台子进程 | 202 + task_id |
| `sync_calendar` | 同步 A 股 / 港股交易日历 | 后台子进程 | 202 + task_id |
| `sync_stock_master` | 同步 A 股 / 港股代码表与热点标记 | 后台子进程 | 202 + task_id |
| `requeue_backtests` | 把卡在 running 的回测重置为排队 | 直接调 DAO | 200 + 重排队条数 |

- **安全与限流**：任务名走服务端固定 argv 白名单，**不接受自定义命令**（非白名单 400）；
  同一任务 5 分钟内二次触发 429，页面按剩余秒数倒计时并禁用按钮。
  限流**以 `task_logs` 落库时间判定**（`db.seconds_since_last_task`），
  gunicorn `--max-requests` 触发的 worker 重启、以及多 worker 部署都不会绕过限流。
- 记录来源 `task_logs` 表：`pipeline`（定时）/ `worker_heartbeat` / `backtest_run` /
  `sync_stock_master` / `sync_calendar` / `manual_*`（手动触发）。
  首次部署后未到调度点时列表为空属正常，页面有对应说明。

### LLM 调用统计与引擎来源标注（2.0，M4，PRD §9.1）

入口：**侧栏「规则与研判」→ LLM 调用统计卡片**；API `GET /api/settings/llm/stats?days=7|30|90|0`
（0 = 全量，上限 365）。首页引擎标签在预测栏标题旁。

- **统计口径（全部来自 `llm_calls` 表的真实埋点，无估算无补数）**：

| 指标 | 含义 |
|---|---|
| 最近调用 | 研判口径最后一次调用时间（不含连通性测试） |
| 调用成功率 | `ok=1` 占比 —— HTTP 拿到响应 |
| 结论采用率 | `used=1` 占比 —— 输出通过 JSON 与枚举校验、真正写进本期结论 |
| 平均耗时 | 单次请求实测（`perf_counter`），含网络往返 |

  **成功率与采用率的差距，就是「接通了但输出不合规」的比例**，这部分同样降级为规则叙事。
  另给分组明细（大盘研判 / 个股观点 / 连通性测试）、失败原因 TOP5、最近 10 次调用明细。

- **不污染口径的三条约束**：未配置/未启用**不记调用**（否则成功率被空跑稀释）；
  连通性测试 `kind=connectivity_test` 单独成组，`business` 段排除它；
  无记录时成功率/耗时返回 `null`，页面显示「—」，**不假报 0%**。
- **首页引擎来源三态**（取自 `runs.engine` / `llm_used` / `engine_note`）：

| 标签 | 触发条件 |
|---|---|
| `LLM 研判 · <model>`（紫） | 本期确实采用了 LLM 结论 |
| `确定性规则`（蓝）+ 降级原因提示条 | 未配置 / 调用失败 / 输出不合规，原因如实展示 |
| `引擎未记录`（灰） | 2.0 之前的历史期，入库时没记过引擎 |
| `未研判`（灰） | 非交易日跳过，本期压根没做研判 |

  **历史期与非交易日一律留 NULL，不回填成 `rule`** —— 那等于替库编数据。
- 点「测试 LLM 连接」后统计自动刷新（那次测试已落库，可立刻看到耗时与结果）。

### 报告池与命中率（2.0，M4，PRD §7）

入口：**侧栏「报告中心」**，路由 `#/reports`；详情 `#/reports/<run_id>`。
旧路由 `#/runs`、`#/report/<id>` **保留兼容别名**，旧书签不失效。
API：`GET /api/runs?limit=30|50|100|200`、`GET /api/report/<run_id>`、`GET /api/report/<run_id>/html`。

- **列表八列**：期号（非交易日打标）/ 生成时间 / 执行日 / 大盘判断 / 综合分 /
  样本数（副行消息数）/ **命中率** / 操作（明细·预测栏·原始报告）。
  顶部四项概览 + 「仅看已对账」筛选。
- **命中率口径（关键，别读错）**：

| 状态 | 库内条件 | 页面显示 | 含义 |
|---|---|---|---|
| 未对账 | `hit IS NULL`（settled=0） | 灰字「未对账」 | t+1 还没到 / 目标日无行情 |
| 真 0% | 已对账但 `hits=0` | `0.0%` | 结算过了，方向全错 |
| 部分/全部对账 | `settled>0` | `hits/settled` 百分比 | **分母是已对账数，不是预测总数** |

  **没结算不等于全错**，把未对账报成 0% 就是编数据。列表同时给 `pending`（待对账条数）自证口径，
  `/api/runs` 随响应下发 `hit_note` 说明，换个消费方也不会误读。
- **整体命中率按「条」加权**（Σhits / Σsettled），**不是各期百分比简单平均** ——
  各期样本量差几十倍时简单平均会严重失真。
- **期号双向联动**：列表「预测栏」→ `#/home?run_id=<id>`（首页自动选中该期）；
  首页预测栏「报告明细」→ `#/reports/<当前期>`；详情页另有「回报告池」入口。
- 详情页命中率与列表**同源同值**（同一个 DAO，不另算一套）。
- 命中率依赖 `predictions.hit` 的对账写入，**对账链路本身未改动**。

### 美股行情底座（2.0，PRD §6.3）

**范围：只做底座，不做预测。** 美股全量主数据入库、快照、K 线、自选都可用；
但**不并进 `build_stock_pool()`**（那是预测流水线输入），所以美股不会出现在每日预测里。
个股页无预测记录时回落 `master + quote`，`predicted=false` + note 如实标注
「暂未纳入每日预测流水线，评分/方向/置信度无数据（不估算）」——**不编造评分**。

```bash
# 同步美股主数据（约 13907 只，含已退市；按 status 区分在市）
docker compose exec -T web python deploy/sync_stock_master.py --markets US
# 三市场一起（默认 A,HK,US，约 130s；每日 08:00 cron 同参数）
docker compose exec -T web python deploy/sync_stock_master.py
```

**数据源与口径（实测，改动前必读）**

| 能力 | 通道 | 关键约束 |
|---|---|---|
| 清单 | 东财 `clist`（m:105/106/107） | `pz` 上限 100（传 500 仍回 100），按代码升序翻页零重叠 |
| 快照 | 腾讯 `qt.gtimg.cn/q=usAAPL` | **字段布局独立于 A股/港股**：PB=f[51]、股息率=f[52] |
| K线 | **东财 `push2his`** | 腾讯 us 四通道已退化（只回 2 根），不可用 |

- **symbol 必须裸代码**：`usAAPL` 可以，`usAAPL.OQ` / `usBRKB` 一律回 `pv_none_match`。
  类别股写 `usBRK.B`——那个点号是**股票类别不是交易所**，见点就切会取成 `BRK`（A 类股，价差千倍）。
- **两套代码口径桥接**：东财清单落库用下划线（`BRK_B`，库内 534 只），腾讯只认点号。
  用户贴 `AAPL.OQ` 也要先剥后缀；实测后缀集合 `OQ`/`N`/`A`/`P`/`AM`（`AM` 是 ARCA 挂牌 ETF，如 `SPY.AM`）。
- **K 线必须 `beg=0&end=20500101`**（开区间），用具体日期区间会被服务端断连；
  `lmt` 被忽略始终返全量（AAPL 10648 根），靠上层截断。
- **美股周/月是东财原生周期**（klt=102/103），**不能再走日线聚合**，否则时间轴整体错位。
  接口回传 `source` / `period_mode`（`native`/`aggregated`/`daily`）+ 中文标签，前端 K 线标题直接展示，口径可自证。
- **东财 push2his 有熔断**（连续 5 次失败冷却 120s）。生产每日少量取数不触发；
  全池回测若纳入美股需控速。

**量/额/市值单位随市场变**（东财 f47/f48/f116 逐值交叉验证）：

| 市场 | 成交量 | 成交额 | 市值 |
|---|---|---|---|
| A股 | 手 | 万元（不换算） | 亿元（不换算） |
| 港股 | 股 | 港元 → /1e4 得万港元 | 亿港元（不换算） |
| 美股 | 股 | 美元 → /1e4 得万美元 | 亿美元（不换算） |

> **f[45] 本来就是「亿」**，再除 1e4 会把 5.12 万亿美元写成 5.12 亿美元。
> 港股此前一直按 A 股单位展示，**成交额虚报 1 万倍**（52 万亿港元），本轮一并修正。
> 自选池列头已去掉写死单位，改为**单元格内随市场标注**（`volume_unit` 副行 + 币种符号），
> 金额自适应进位到「万亿」，避免腾讯控股 31762 亿港元被写成 3.18 亿。

### 可调规则（43 项）

三层权重、方向阈值、基本面分档、估值阈值、技术面权重、大盘广度线、回测震荡阈值等，
权威源是指标管理的 rule 版本（见上节）；「规则与研判」页仍可快速调整，保存即生成新版本并生效。
参数含义与调参思路见 [docs/RULES.md](docs/RULES.md)。

### 分析口径（防幻觉硬约束）

1. **所有结论由显式规则推导**，每条依据在报告中展示加减分过程，可逐条复核。
2. **数据缺失只标「数据缺口」**，绝不估算填充、不编造数字。
3. **不预测具体股价点位，不提供买卖/仓位指令**；「方向」是相对次一交易日的强弱倾向。
4. 估值层未使用「历史 PE 分位」（公开接口不稳定），改用 PE 绝对水平 + 52 周股价位置 + PEG。
5. 52 周高低为**收盘口径**；区间涨跌幅用原始收盘价重算。
6. LLM 研判被硬约束：只允许基于传入数据推演，输出强制 JSON，调用失败自动回退规则。

## 数据源（均已实测）

| 数据 | 接口 | 口径 |
|---|---|---|
| A股人气 | `emappdata.eastmoney.com/stockrank/getAllCurrentList` | 人气榜 TOP100 |
| A股热股 | `dq.10jqka.com.cn/fuyao/hot_list_data/.../stock?stock_type=a` | 热股榜 TOP100 |
| 港股热点 | `push2.eastmoney.com/api/qt/clist/get`（fid=f6/f3） | 成交额/涨幅代理（东财人气榜不覆盖港股） |
| 行情/PE/PB | `qt.gtimg.cn/q=` | 批量快照（GBK）；**A股/港股/美股三套字段布局**，量额市值单位分别解析 |
| 日线（A/港） | `web.ifzq.gtimg.cn/appstock/app/fqkline/get`（A）/ `hkfqkline`（港） | 前复权 250 根 |
| 日线/周线/月线（美） | `push2his.eastmoney.com/api/qt/stock/kline/get` | `secid=105/106/107.<code>`；**原生周期** klt=101/102/103 × fqt=0/1/2；须 `beg=0&end=20500101`，`lmt` 无效返全量 |
| 美股成交额榜 | `push2.eastmoney.com` `clist`（m:105/106/107，fid=f6） | 热度代理口径，**含 ETF**（SPY/QQQ）；单独取，不并进预测池 |
| 财务 | `datacenter.eastmoney.com` `RPT_F10_FINANCE_MAINFINADATA` | ROE / 增速 / 负债率 / 现金流 |
| 快讯 | `np-listapi.eastmoney.com` `getNewsByColumns` | 7x24 |
| 指数广度 | `push2.eastmoney.com` `ulist.np` f104/f105/f106 | 涨跌家数 |
| 全量清单 | `push2.eastmoney.com` `clist`（A/HK/US 三套 fs） | 代码 / 名称 / 行业 / 上市日 / 有无报价；**含已退市标的**，靠 `f2` 是否有报价区分在市 |

> 港股热点采用成交额/涨幅榜作为**热度代理口径**（东财人气榜接口不覆盖港股、同花顺港股接口 Param Error），报告中已如实标注。该接口偶发空响应，当期港股池为空时系统优雅降级。

## 安全

- 口令以 **PBKDF2-SHA256**（每账号独立 salt）哈希存 `users` 表，服务端签名会话（HttpOnly + SameSite=Lax，8 小时）
- 登录 CSRF、失败 5 次锁定 15 分钟、安全响应头（CSP / X-Frame-Options / nosniff）、路径穿越防护
- **XFF 信任（§12.3 修复）**：客户端 IP 默认只认 TCP 对端，伪造 `X-Forwarded-For`
  无法绕过登录锁定；经反代部署时配置 `SF_TRUSTED_PROXIES`（可信代理 IP/CIDR）+
  nginx 覆盖式 XFF `$remote_addr`，应用从右往左剥可信跳取真实客户端。
  详见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)「XFF 信任」节
- **代码不包含任何真实凭据**；SECRET_KEY、LLM Key 走环境变量或 `data/`（已 gitignore）；
  登录口令只在首次建库时从环境变量读一次用于播种，之后**只存哈希**
- 登录失败**不区分**"账号不存在"与"口令错误"（避免账号枚举）；账号禁用单独提示
- 仅 IP 直连无 SSL，建议受信网络使用；公网部署请加 HTTPS（需备案域名）

### 账号与改密

口令落库（`users` 表），**库是唯一权威**。`SF_ADMIN_PASSWORD` 只在库为空时用于播种，
之后改它不生效——这是刻意的：原来口令只在环境变量里，web / worker / cron 各读一次，
改一处漏一处就会出现"到底哪个密码生效"。

```bash
# 首次部署：环境变量里的口令会被播种成 admin 账号（must_change=1，登录时提示改密）
# 之后改密走接口（需登录 + CSRF）：
curl -X POST localhost:8501/api/account/password -b ck.txt \
  -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"old_password":"旧口令","new_password":"新口令至少8位"}'

curl -b ck.txt localhost:8501/api/account        # 当前账号信息（不含哈希）
```

- 强度要求：≥ 8 位、不在常见弱口令表、至少 4 种不同字符、不能与原口令相同
- 改密成功后**当前会话保持**（不会刚改完就被登出）
- 忘记口令时：库里删掉该账号行再重启（库空 + 环境变量有口令 → 重新播种），
  或直接 `UPDATE users SET password_hash='<新哈希>' WHERE username='admin'`

## 定时任务

```cron
# 每日 22:00 跑分析流水线
0 22 * * * cd /var/www/stock-forecast && /usr/bin/docker compose exec -T web python run_pipeline.py >> /var/log/stock-forecast-cron.log 2>&1
# 每日 08:00 同步全量个股主数据（stock_master，三市场约 130s）
# 必须带 US：漏了美股 13907 只就停在首次同步那天，退市/改名不再更新
0 8 * * * cd /var/www/stock-forecast && /usr/bin/docker compose exec -T web python deploy/sync_stock_master.py --markets A,HK,US >> /var/log/stock-forecast-cron.log 2>&1
# 每周日 08:15 同步交易日历（market_calendar）
15 8 * * 0 cd /var/www/stock-forecast && /usr/bin/docker compose exec -T web python deploy/sync_calendar.py >> /var/log/stock-forecast-cron.log 2>&1
```

每日 22:00 在容器内执行，消息面窗口 = 当日 00:00 至执行时点，预测**次一交易日**。

交易日历（`market_calendar`）是"次一交易日"和回测收益归属的判据。`install-docker.sh` 第 7 步会自动同步一次
（A 股 + 港股，历史 640 天 / 未来 400 天），之后靠上面这条周任务滚动延展。日历缺失时系统不会报错，
而是降级 `weekday_fallback`（只认周一到周五，春节国庆照常开市）——所以**看 `/api/market/session`
的 `calendar_source` 是否为 `db`** 来判断它是否生效；核验脚本见下节。

## 验收

`deploy/test/` 下是可独立运行的验收脚本。**其中六个会 `DELETE FROM` 整表**（为了可重复执行：
`verify_watchlist` / `verify_home_m1` / `verify_llm_stats` / `verify_backtest_async` / `verify_us_market` / `verify_upgrade`），
所以必须用独立测试库，脚本自带库名守卫（`_guard.require_test_db`）会拦住非测试库：

```bash
# 一次性：建测试库并授权
docker compose exec mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e \
  "CREATE DATABASE IF NOT EXISTS zstock_test CHARACTER SET utf8mb4;
   GRANT ALL ON zstock_test.* TO 'zstock'@'%'; FLUSH PRIVILEGES;"

# 不需要数据库（纯静态契约 + 纯逻辑）
docker compose exec -T web python deploy/test/verify_contracts.py

# 需要数据库 —— 一律指定 zstock_test
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_calendar.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_account.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_stock_master.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_backtest_async.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_indicators.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_home_m1.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_db_rewrite.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_p0_1_guard.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_session.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_p0_fixes.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_watchlist.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_xff.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_system_config.py
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_app_split.py

# LLM 调用统计与引擎标注（§9.1：埋点四种真实路径用假 HTTP 层，不打外网；
# 统计口径/采用标记/runs 引擎四态落库/API 契约）
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_llm_stats.py

# 报告池命中率（§7：造数覆盖三态全形态——未对账 null / 部分对账分母取已对账数 /
# 全中 100% / 全错真 0.0 / 非交易日无预测；hit=0 与 NULL 严格区分）
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_reports.py

# 美股底座（§6.3：合成腾讯响应串按真实抓包值构造，假 HTTP 层精确匹配 symbol——
# 错误拼法会真实失败不被宽松替身掩盖；代码校验/symbol 桥接/美股独立布局/
# 三市场单位/东财 K 线路由与原生周期/自选全链路/API 契约）
docker compose exec -T -e DB_NAME=zstock_test web python deploy/test/verify_us_market.py

# 自选池真实 HTTP 联调（打真实运行服务 + 生产库 + 真实腾讯/东财行情；
# 自建联调数据，try/finally 清理并复核三表回到基线，不清空任何既有表）
docker compose exec -T web python deploy/test/smoke_watchlist_http.py

# 系统配置真实 HTTP 联调（只改 system 配置节并 finally 恢复原值，不删业务数据）
docker compose exec -T web python deploy/test/smoke_system_config_http.py

# 任务状态真实 HTTP 联调（§9.3：队列计数比对库内真值、真实起子进程跑完写回终态、
# 限流按任务隔离；只触发 requeue_backtests 与 sync_calendar，不动预测/主数据）
docker compose exec -T web python deploy/test/smoke_tasks_http.py

# LLM 统计真实 HTTP 联调（§9.1：统计逐值对账库内真值、预测接口引擎与库一致；
# 连通性测试用必然连不上的 127.0.0.1:9 验证失败留痕，不打外网、不产生费用、
# 不改生产 LLM 配置；只删本轮自己写入的 llm_calls 记录）
docker compose exec -T web python deploy/test/smoke_llm_stats_http.py

# 报告池真实 HTTP 联调（§7：/api/runs 与 /api/report/<id> 的命中率与库内 GROUP BY
# 逐值对账；全程只读业务数据，不写 runs/predictions、不触发流水线、不改配置。
# 生产库暂无「真 0%」「部分对账」样本时如实 SKIP 并标注由造数脚本覆盖）
docker compose exec -T web python deploy/test/smoke_reports_http.py

# 美股底座真实 HTTP 联调（§6.3：真实端口 + 生产库 + 真实腾讯/东财源；
# 主数据规模/代码校验/predicted=false 回落/单位与东财 f47-f48-f116 交叉验证/
# K 线三周期/类别股 BRK_B 等价/自选链路。临时账号 __smoke_us__ finally 删除，
# 全程只读业务数据。生产自选池无美股时该子项如实 SKIP，由 verify_us_market 造数覆盖）
docker compose exec -T web python deploy/test/smoke_us_market_http.py
```

**前端渲染冒烟**（Node + jsdom，跑真实 antd 渲染，不打后端）：

```bash
cd build
node test/render-smoke.js              # 通用页面契约
node test/render-smoke-indicators.js   # 指标管理
node test/render-smoke-m2m3.js         # 自选/异步回测
node test/render-smoke-watchlist.js    # 自选池 24 列 + 美股未预测态/币种单位/万亿进位
```

**已知环境限制（非代码缺陷，如实标注）**：
`verify_upgrade.py` 需要 `zstock_legacy` 库权限，当前环境不具备；
境外 RSS（FT/CNBC）SSL EOF 属网络环境问题，脚本已容错。

> 五套真实 HTTP 联调**自建临时账号并在 finally 删除**，不依赖 `SF_ADMIN_PASSWORD`：
> 生产 admin 口令可能已在页面内改过（库是唯一权威，环境变量不再匹配），
> 脚本不会重置真实管理员口令。

> 守卫规则：`DB_NAME` 名称里不含 `test` 时直接拒绝（`deploy/test/_guard.py`）。
> 确实要在已确认可清空的库上跑，用 `SF_TEST_ALLOW_PROD=1` 显式放行，会先打印警告并倒计时 5 秒。
> `verify_calendar.py` 不删数据；它依赖日历表有数据，若被前序脚本清空会自动调 `sync_calendar` 补回来。
> 前端渲染冒烟不需要后端：`cd build && node test/render-smoke.js`。

## 已知限制

- 港股基本面缺失（东财 F10 不覆盖）导致置信度偏低，属数据可得性限制，非模型问题
- 消息面情绪为关键词规则匹配，反映词频倾向，不构成语义理解或观点判断
- 东财港股成交额榜接口偶发空响应，当期港股池为空时系统优雅降级
- **腾讯已不返回北交所 K 线**（`bj920002` 的 `qt` 有行情但 `day: []`，qfq/裸接口均如此），
  所以北交所标的跌出 K 线底座、全池回测池里没有 BJ。`verify_p0_fixes.py` 的对应断言
  依赖真实网络，会因此失败——属数据源退化，不是代码回归
- **全池回测要有意义必须先积累多期预测**：只剩一天的预测时，信号全部落在最后一根 K 线上、
  无下一交易日可成交，任务会明确报错（不是给出"收益 0%"的假结论）
- K 线增量写库有"后复权因子上班"校验（0.5~2.0 比值守卫），但腾讯后复权是**滚动基准**，
  除权后历史整体重算，增量 upsert 天然有断口风险；根治要改存「不复权价 + 复权因子」，未开工

## 文档

- [部署指南](docs/DEPLOYMENT.md) — 服务器部署、nginx 反代、cron、凭据管理
- [规则调参指南](docs/RULES.md) — 43 项参数含义与调参思路
- [变更日志](CHANGELOG.md)
