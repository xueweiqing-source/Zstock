# Zstock · A股/港股预测分析平台

每日自动抓取 **TOP100 热点 A 股 / 港股**，用三层框架（基本面 → 估值 → 技术面）交叉验证，输出**次一交易日**市场预测，支持回测对账与规则可视化调参。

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
| **LLM 研判** | 可插拔（OpenAI 兼容：DeepSeek / Mimo 等），未配置自动降级为规则叙事 |
| **Web 平台** | 总览 / 报告中心 / 个股工作台（K 线四面板：蜡烛+量+MACD+RSI）/ 回测与准确率（含策略绩效）/ 规则与研判 |

## 快速开始

### Docker（推荐，生产同款）

```bash
# 1. 生成凭据并启动（web + mysql）
bash deploy/install-docker.sh

# 2. 手动跑一期
docker compose exec web python run_pipeline.py

# 3. 打开 http://127.0.0.1:8501
```

### 本地开发（SQLite 兜底）

```bash
python3.11 -m venv venv
./venv/bin/pip install -r requirements.txt
export SF_ADMIN_PASSWORD=你的登录口令
./venv/bin/python run_pipeline.py
SF_URL_PREFIX= ./venv/bin/python webapp.py
```

> 未设置 `DB_HOST` 时自动使用 SQLite（`data/forecast.db`），无需起 MySQL。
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
│  └──────────────────┘    └───────────────────────────┘  │
│            ↑  nginx 反代 /forecast/                      │
└─────────────────────────────────────────────────────────┘
```

## 目录结构

```
Zstock/
├── Dockerfile              # python:3.11-slim + gunicorn
├── docker-compose.yml      # web + mysql 编排（低内存调优）
├── config.py               # 配置：路径/鉴权/抓取参数/43 项规则默认值/凭据校验
├── scrapers.py             # 热股池、行情、K线、财务、消息面、指数广度
├── indicators.py           # MA / MACD / RSI / KDJ（标量 + 序列版）
├── backtest.py             # 策略回测器（纯 Python）：资金曲线/回撤/胜率/夏普 + CLI
├── analysis.py             # 三层打分 + 交叉验证 + 大盘预测 + 消息情绪
├── llm.py                  # LLM 研判（OpenAI 兼容，可降级）
├── db.py                   # 数据层：MySQL（2.0 起仅 MySQL，SQLite 后端已移除）
├── report_gen.py           # HTML 报告生成（无 JS、内联样式、涨红跌绿）
├── webapp.py               # Flask 平台入口（仅 app = create_app()）
├── run_pipeline.py         # cron 主入口
├── app/                    # 应用工厂 + blueprints（auth/home/predictions/reports/stock/backtest/settings/system）
├── services/               # 服务层：providers（东财/腾讯/同花顺/RSS）+ session（市场交易时段状态机）
├── templates/              # Jinja2 页面模板
├── deploy/
│   ├── install-docker.sh           # Docker 一键部署
│   ├── backfill_klines.py          # K 线历史回补（后复权，量化底座）
│   ├── migrate_2_0.py              # 2.0 schema 幂等迁移（唯一 schema 源 deploy/schema/schema_2_0.sql）
│   ├── proxy/                      # 独立 mihomo 代理容器（容器访问国外新闻源）
│   ├── mysql-tuning.cnf            # MySQL 低内存调优
│   └── nginx-forecast.conf         # 反代片段
├── docs/                   # 部署指南 / 规则调参指南
└── data/                   # 运行时（规则/LLM 配置、文件副本，不入库）
```

## 配置

### 环境变量（凭据，**代码不落任何真实密钥**）

| 变量 | 必填 | 说明 |
|---|---|---|
| `SF_ADMIN_PASSWORD` | **必填** | 登录口令。缺失或弱口令时拒绝启动 |
| `SF_ADMIN_USER` | 可选 | 登录账号，默认 `admin` |
| `SF_SECRET_KEY` | 可选 | 会话签名密钥。缺省时自动生成并持久化到 `data/secret_key.txt` |
| `SF_URL_PREFIX` | 可选 | 反代子路径前缀，生产 `/forecast`，本地调试留空 |
| `DB_HOST` | **生产必填** | MySQL 主机。留空则使用 SQLite 兜底（本地开发） |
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

**本地开发（SQLite）**：未设 `DB_HOST` 时用 `data/forecast.db`，结构一致。

### 可调规则（43 项）

三层权重、方向阈值、基本面分档、估值阈值、技术面权重、大盘广度线、回测震荡阈值等，均可在 **Web「规则与研判」页**调整，保存即生效。参数含义与调参思路见 [docs/RULES.md](docs/RULES.md)。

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
| 行情/PE/PB | `qt.gtimg.cn/q=` | 批量快照（GBK） |
| 日线 | `web.ifzq.gtimg.cn/appstock/app/fqkline/get`（A）/ `hkfqkline`（港） | 前复权 250 根 |
| 财务 | `datacenter.eastmoney.com` `RPT_F10_FINANCE_MAINFINADATA` | ROE / 增速 / 负债率 / 现金流 |
| 快讯 | `np-listapi.eastmoney.com` `getNewsByColumns` | 7x24 |
| 指数广度 | `push2.eastmoney.com` `ulist.np` f104/f105/f106 | 涨跌家数 |

> 港股热点采用成交额/涨幅榜作为**热度代理口径**（东财人气榜接口不覆盖港股、同花顺港股接口 Param Error），报告中已如实标注。该接口偶发空响应，当期港股池为空时系统优雅降级。

## 安全

- 口令以 **PBKDF2-SHA256** 哈希存储，服务端签名会话（HttpOnly + SameSite=Lax，8 小时）
- 登录 CSRF、失败 5 次锁定 15 分钟、安全响应头（CSP / X-Frame-Options / nosniff）、路径穿越防护
- **代码不包含任何真实凭据**；口令、SECRET_KEY、LLM Key 全部走环境变量或 `data/`（已 gitignore）
- 仅 IP 直连无 SSL，建议受信网络使用；公网部署请加 HTTPS（需备案域名）

## 定时任务

```cron
0 22 * * * cd /var/www/stock-forecast && /usr/bin/docker compose exec -T web python run_pipeline.py >> /var/log/stock-forecast-cron.log 2>&1
```

每日 22:00 在容器内执行，消息面窗口 = 当日 00:00 至执行时点，预测**次一交易日**。

## 已知限制

- 港股基本面缺失（东财 F10 不覆盖）导致置信度偏低，属数据可得性限制，非模型问题
- 消息面情绪为关键词规则匹配，反映词频倾向，不构成语义理解或观点判断
- 东财港股成交额榜接口偶发空响应，当期港股池为空时系统优雅降级

## 文档

- [部署指南](docs/DEPLOYMENT.md) — 服务器部署、nginx 反代、cron、凭据管理
- [规则调参指南](docs/RULES.md) — 43 项参数含义与调参思路
- [变更日志](CHANGELOG.md)
