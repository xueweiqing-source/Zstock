# 变更日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/) 思路记录变更。

## [规则与研判页签拆分] - 2026-12-29

「规则与研判」由单页长表单按能力拆为 3 个页签（`#/settings`），样式对齐「回测与准确率」页签：

- **页签与路由**：规则与研判（`#/settings`，默认）/ LLM 研判配置（`#/settings/llm`）/ 系统配置
  （`#/settings/system`），切换写入 hash 支持深链与前进后退；`#/settings/rules` 兼容为规则页签，
  `#/settings/tasks` 仍为独立任务状态页；未知子路径回落规则页签。
- **懒加载与保活**：页签首次激活才挂载并请求数据；已访问页签切换时保活不重复请求。
- **分区保存**：规则页签保存只提交 `{ rules }`，LLM 页签只提交 `{ llm }`，系统配置沿用
  `POST /api/settings/system`；某分区保存失败不再影响其他分区已填内容。
- **修复 API Key 掩码回填**：`GET /api/settings` 不再下发 `llm.api_key` 掩码串（改为空串 +
  `api_key_set` 标记），避免前端回填后保存把真实 Key 覆盖成掩码；Key 留空保存表示保持原值。
- **LLM 调用统计**并入 LLM 研判配置页签下半部，不单独成页签。
- 新增 `build/src/pages/settings-rules.js` / `settings-llm.js` / `settings-system.js`，
  重写 `build/src/pages/settings.js` 为页签容器；需求见 `docs/PRD-规则与研判Tab拆分.md`，
  交互原型 `docs/prototype/settings-tabs.html`；新增冒烟测试 `build/test/render-smoke-settings.js`。
- 重新构建 `static/js/bundle.js`。

## [表格列头滚动冻结] - 2026-12-24

- **烟蒂股榜单**（`build/src/pages/value-screen.js`）与**单只深度分析已分析报告列表**
  （`build/src/pages/value-analysis.js`）的表格启用表头吸顶：内容向下滚动时列头冻结在内容区顶部，
  列头上方的说明/筛选/汇总卡片不冻结。
- 新增 `build/src/core/sticky.js`：自动识别最近的内部滚动容器（线上外壳的 `.content` 带 20px 内边距），
  按容器 `padding-top` 设置 `offsetHeader` 负偏移，并把容器交给 antd 同步横向滚动条，
  避免滚过的行从表头与容器顶部之间的空隙露出；整页滚动布局下偏移为 0。
- 重新构建 `static/js/bundle.js`。

## [单只深度分析：列表增加四层结论列] - 2026-12-24

「价值投资分析 → 单只深度分析」列表页新增四列，直接展示各报告的凡人资本分析四层结论：

- **四层结论元数据**（`services/value_reports/_layers.json`）：为 15 份报告整理四层摘要
  （结论文字 + 色调 good/warn/bad/neutral），`services/value_reports.py` 随列表接口每项返回
  `layers`（第一层·基本面 / 第二层·估值 / 第三层·技术面 / 第四层·大师视角）。
- **前端列表**（`build/src/pages/value-analysis.js`）：在「市场」与「报告日期」之间新增
  「第一层·基本面 / 第二层·估值 / 第三层·技术面 / 第四层·大师视角」四列，按色调着色（绿/黄/红/灰），
  超长文本省略并可悬停查看全文，表格支持横向滚动；未配置摘要的报告显示「—」。
- 新增报告时按报告 id 在 `_layers.json` 补充对应四层摘要即可。

## [单只深度分析：已分析报告列表] - 2026-12-24

「价值投资分析 → 单只深度分析」由单一分析表单改为**已分析报告列表 + 报告详情**：

- **报告入库**：`股票分析报告汇总` 中的 15 份凡人资本分析 HTML 报告（自包含、无脚本无外链）
  复制到 `services/value_reports/`，随镜像/版本发布；命名约定 `代码_名称_日期.html`，
  多标的合集用 `-` 拼接（如 `000333-000651-600690_美的格力海尔_20261210.html`），
  新增报告按约定放入目录即自动出现在列表，无需改代码。
- **数据层**（`services/value_reports.py`）：扫描目录解析代码/名称/市场/报告日期/标题，
  按报告日期倒序；A股 6 位代码、港股 5 位代码、其余为美股；`ANT_Anthropic` 标注「未上市」。
- **接口**（`app/blueprints/value_analysis.py`）：新增 `GET /api/value-analysis/reports`
  列表与 `GET /api/value-analysis/reports/<id>` 原始 HTML（均需登录，按目录白名单读取，防路径穿越）。
- **前端**（`build/src/pages/value-analysis.js`）：列表列展示代码/名称/市场/报告日期/操作，
  点击「分析详情」在页内 iframe 查看对应报告（含报告头部信息与「新窗口打开」「返回列表」）；
  原有「发起新分析」（凡人资本分析技能实时生成）保留为列表右上角可展开表单，烟蒂股榜单的
  「深度分析」入口行为不变。

## [烟蒂股筛选改为手动触发] - 2026-12-13

- **取消每日定时重跑**：移除调度器 `JOBS` 中的 `sched_value_screen`、`config.py` 的
  `sched_value_screen` 时刻与 `SCHEDULE_LABELS` 条目；设置页不再出现「烟蒂股筛选时刻」。
- **只保留手动触发**：页面「立即重跑」（`POST /api/value-screen/refresh`，web 进程后台线程）
  与 `python deploy/value_screen.py` 运维执行不变；`task_logs`/当期榜单落库口径不变。
- **页面文案**：去掉「每日 22:30 定时…」「定时任务 … 自动运行」等描述。

## [烟蒂股每日筛选（定时任务）] - 2026-12-12

「价值投资分析」从单只手动分析扩展为**每日全市场筛选**：需求见
`docs/需求-烟蒂股每日筛选.md`（v0.3，含 7 项口径决策与验收标准）。

- **口径**：A 股/港股中同时满足 ① 连续现金分红 ≥ 10 年（A 股按除权除息日年度、
  港股按 `ASSIGN_PERIOD` 财报年度）② 股息率 > 3%（TTM 每股分红 ÷ 当日收盘价）
  ③ 盈利质量同行前 1/3（一般行业用毛利率+净利率，金融分组用加权 ROE+净利率；
  同行样本 < 5 只降级为中位数门槛）。达标股**全部入榜不截断**，综合分
  = 股息率 0.4 + 连续年数 0.2 + 毛利率/ROE 0.2 + 净利率 0.2。
- **调度**：新增 `sched_value_screen`（默认 **22:30**，收盘后 + LLM 折扣时段），
  注册进 `services/scheduler.py` 的容器内调度（非交易日自动 `skipped`，幂等不重入）。
- **数据层**（`services/value_screen.py`）：只用生产机可达的
  `datacenter-web` / `datacenter.eastmoney.com/securities` / `push2delay2`（clist）；
  A 股分红与年报走批量报表（实测 **79s** 跑完 5,933 只、入榜 111 只）；
  港股无批量接口 → 逐只抓 + `dividend_history` 本地缓存，支持断点续跑冷启动回填。
- **落库**：新增 `dividend_history` / `value_screen_runs` / `value_screen_items`
  三张表（`deploy/schema/schema_2_0.sql`），榜单按 (交易日, 市场区) 覆盖式写入，重跑幂等。
- **接口**（`app/blueprints/value_screen.py`）：`latest` / `runs` / `run/<id>` / `item` /
  `refresh`（后台线程 + 跨进程并发保护）/ `export`（CSV，带 BOM）。
- **前端**：`#/value` 改为双 Tab——「烟蒂股榜单」（默认，含口径说明、历史期次、
  分组筛选、分页、明细抽屉与分红流水、一键转深度分析、CSV 导出）+「单只深度分析」。
- **实测修正**（生产机 36.151.142.130）：东财报表 `sortColumns` 只有部分报表接受——
  分红报表带上排序字段会整页返回空；港股派息文本需按「相当于港币 → 派港币/港元 →
  纯派息」优先级折算，只有人民币/美元且无港元折算的如实跳过；港股财务改用
  `RPT_HKF10_FN_MAININDICATOR`（`GMAININDICATOR` 不含银行/保险），并用 `ORG_TYPE`
  校正金融分组。
- **连续年数不被窗口截断**：门槛仍只回看 11 年，但连续分红年数改为从 `dividend_history`
  按 `window_start - 25` 回推（否则入选股全被压成 11 年，年数分位失效）；A 股需一次性
  `python deploy/value_screen.py --backfill-dividend-a 1990` 宽窗回填（约 10 万行，分批写库），
  每日增量请求量不变。
- **小样本降级加绝对下限**：同行样本不足降级为中位数门槛时，另需 ROE≥6% 且净利率≥5%，
  不达标计入 `dropped_peer.degraded_floor`（此前港股放进了 ROE 1.3% 的弱盈利股）。
- **特别分红标注**：TTM 分红 > 上一完整年度 2 倍、或方案明示「特别股息」的，
  备注标「股息率需复核」，榜单名称旁显示「待核」标签；A 股名称对齐空格入库前清掉。
- **报表翻页防截断**：东财报表单页超时会导致分红表被静默截断（实测 A 股入榜 111 → 0
  仍报成功）；现每页重试 3 次，仍失败或页数对不上则整市场记为 failed，不覆盖既有榜单。

- **榜单列排序**：表头点击三态排序（升序 → 降序 → 取消），`sort_by`/`sort_dir` 走
  服务端白名单字段全量排序后再分页（空值排最后），排序变更回到第 1 页。

## [价值投资分析（凡人资本分析技能）] - 2026-12-11

新增侧栏菜单「价值投资分析」（`#/value`），把「凡人资本分析」Skill 落到 Web 端：

- **数据层**（`services/value_analysis.py`）：东财 F10 近 10 年年报（利润表/资产负债表/现金流量表）
  + 主要指标 + 分红方案 + 主营构成；按 5 年一批规避单次报告期上限；K 线用后复权
  （前复权长周期大额分红会出现负价，位置分位/回撤失真）。港股/美股 F10 接口不可直连，
  仅行情/K 线，财务表缺口如实标注、不估算。
- **分析层**：提示词原样取自仓库内 `skills/凡人资本分析`（SKILL.md + references，约 3.9 万字符）；
  LLM 走既有 OpenAI 兼容配置（`llm.chat_markdown`，超时 140s，kind=`value_analysis` 计入调用统计）；
  未配置/失败时降级为确定性「数据底稿」Markdown（六张表仍可见）。
- **接口**（`app/blueprints/value_analysis.py`）：`GET /api/value-analysis/meta`、
  `POST /api/value-analysis/analyze`（登录 + CSRF，代码格式按市场校验）。
- **前端**（`build/src/pages/value-analysis.js`）：代码/名称远程搜索（stock_master）、
  市场切换、耗时计时、数据缺口提示、`marked + DOMPurify` 渲染 Markdown、复制/下载。
- **技能分发**：已安装至 Qoder 用户级技能目录，并在仓库内保留两份：
  `skills/凡人资本分析/`（后端提示词 + Dockerfile COPY）与 `.qoder/skills/凡人资本分析/`（项目级 Skill）。

## [2.0.0-M5 整改收口] - 2026-12-11

对照 PRD 在真实环境（Docker + MySQL 8 + 生产库 + 真实数据源）做了一轮实现度评估，
产出 `docs/整改清单-Zstock-2.0.md`（真实环境评估版），再**按 P0 → P1 → P2 顺序全部执行完毕**：
**P0 7/7 · P1 6/6 · P2 2/2**——其中 P0-7 / P1-6 是执行中新发现、当场修掉的。

本版本**不含新业务方向**，全部是可验证的质量修复。下面每个数字都是本轮实测值，不是估算；
每条结论都有对应套件或连测背书，评估基线见整改清单「二、实测证据」。

### P0 生产可用性（7 项）

| 项 | 问题 | 处置与实测 |
|---|---|---|
| P0-1 | 首屏 **5.35s**：gunicorn worker 回收阈值把热进程杀掉，几乎每次首访都是冷启动 | 调整回收阈值 + `is_hard_disconnect()` 让断连快速失败（省掉 3 次退避共 **3.6s**）；冷启动 **5.35s → 1.20s**（P2-2 后 **0.36s**）；30 连测全 < 25ms、零尖峰 |
| P0-2 | 定时任务裸挂宿主机 crontab，容器化后实际失效 | 新增 `services/scheduler.py`，**6 个定时任务容器内调度**；实测自动触发 **2.9s 完成**、幂等无重复；宿主 crontab 改为只做清理 |
| P0-3 | 结算逻辑混在 `run_pipeline.py` 里，跑预测就得连带结算 | 抽出 `services/settle.py` 独立任务；`verify_settle` **30/30**；过期目标日走日线兜底，并校验「前一交易日 == 预测生成日」口径 |
| P0-4 | 指数缺数据时返回 **0**，前端把 0 当好数据画进分时 | `_px()` 统一把 0 / NaN / Inf 归一为 `None`；19 张卡片实测**零 0 值** |
| P0-5 | 休市或数据源挂掉时指数栏整片空白 | 新增 `deploy/sync_index_daily.py`，回补 **19/19 指数 / 4,750 行**；模拟数据源全挂时 **19/19 卡片从日线复活**；真实限流下实测「13 张卡片用 index_daily 兜底」 |
| P0-6 | 回测区间与实际数据区间不符，曲线画不全也不提示 | 区间从曲线**反推实际数据区间** + 详情/对比**双端提示**；`backfill_klines --auto` 与调度对齐，实跑 15 只写入 **17,920 行**；`verify_p0_6` 全通过 |
| P0-7 | **（执行中新发现）** `source_gate` 短路返回值被调用方写脏 | 短路返回改**深拷贝**；`NAME_CODE` 统一 code 口径 + `_dedupe()` 兜底。摘除/恢复东财三种状态实测均 **19 张零重复** |

### P1 功能补齐（6 项）

| 项 | 问题 | 处置与实测 |
|---|---|---|
| P1-1 | 回测对比组只能临时存内存，刷新即丢、无法复现 | `bt_compare_groups` 落库 + 6 个 DAO + 5 个接口；`verify_p1_1` 全通过（DAO 14 + HTTP 18）；重名回 409「对比组「X」已存在，换个名字或删掉旧的」；失效成员以 `missing` 如实带出（3 组死 1 仍可对比；2 组死 1 → 409 并点名 id） |
| P1-2 | 命中率对账挂在旧路由 `#/accuracy`，与回测管理割裂 | 新增 `BacktestHub`（`a-tabs`：回测任务 / 预测对账），`#/backtest`、`#/backtest/accuracy`、旧 `#/accuracy` **三入口归一**；旧页改标题为「预测对账（命中率口径）」并重写口径说明，不再是孤岛 |
| P1-3 | KOSPI 下拉可选但**后端根本不支持**，选了只会空/造数 | 新增 `MARKET_LIMITS["kr"]`，`/api/pool/stocks?market=kr` 返回 `market_limit`/`market_limited` 且 **total=0 不造数**；前端加「韩国 KOSPI（仅指数）」+ 警示条 + 同步按钮禁用（文案「韩国主数据不可同步」）。a/us/空 三态实测不受影响（5542 / 12943 / 21178） |
| P1-4 | 首页预测栏只能看，想加自选得跳页面 | 操作列接入既有 `AddWatchModal`（第三动作「加自选」），成功回提示；`render-smoke` 扩到 **17/17**（含点击弹窗 + 分组多选 + 代码回显三条交互断言） |
| P1-5 | 对比视图看不出谁最好，回撤大反而被当成优 | `METRICS` 改四元组 `[key, 标签, 是否百分比, 最优方向]`（`max` / `min_abs` / `min` / `null`）；按指标排名 → 列顺序随名次、列标题带「第N名」、每行最优底色高亮（**回撤按绝对值最小**判定）；曲线加「对数坐标（累计净值倍数）」开关，纵轴 `type:'log'` 画恒正倍数并画 1.0 锚线 |
| P1-6 | **（执行中新发现）** `verify_system_config.py` 会**清空 `users` 表** | 改为专用临时账号，不再动业务账号；实测 admin 哈希前后一致、`users` 仍只有原账号、**105/105** |

### P2 工程化（2 项）

- **P2-1 前端按页面拆模块**（`build/src/main.js` 4,569 行单文件）
  - 拆成 **26 个文件**：`core/`（api 客户端 / 格式化口径 / 回测元数据 / echarts 按需注册）、
    `layout/`（登录页 / 侧栏布局）、`components/`（K 线面板 / 加自选弹窗）、`pages/`（14 个页面）
  - 路由抽成 `router.js`：**唯一一份 URL ↔ 页面映射**，替代原先散在
    `parseRoute` + `pageMap` + `App.components` + `app.component()` 四处的写法
  - 模板预编译插件从「只认 `main.js`」改为「认 `build/src` 下所有源文件」
  - **产物等价证据**：预编译模板 20 处 / 0 失败（与拆分前一致）；`new Function` 与 `eval` 均 **0**
    （CSP `script-src 'self'` 仍成立）；bundle 2,357,919 → 2,370,359 B（**+0.53%**）
- **P2-2 东财限流治理**（首页 1.2s 一直被当成"网络慢"）
  - ① 熔断**指数退避**：冷却 120s → **600s 起、×2、封顶 3600s**，成功即清零；
    新增 `peek()` 只读预判（不消耗半开试探名额）
  - ② **指数降级链反转**：腾讯为主、东财只补缺（原为东财为主，东财一挂就全体排队）
  - ③ **请求合并**：一次刷新 11 个请求 → **腾讯 1 + 东财 1**（原 5 + 6）；
    指数类 `INDEX_HTTP_TIMEOUT=6` + `retries=1`
  - ④ **`_throttle` 由全局锁改按 host 计时**：限流是对端策略，腾讯那 1 个请求不必等东财的 3 个
  - 实测：东财健康 `index_cards` **1.20s → 0.36s**；东财全挂 **0.51s / 19 张卡 / 零 0 值 / 10 连测无尖峰**；
    熔断期间对东财请求数 **7 → 0**；NO_PROXY 六项（4 直连 + 2 走代理）全对；
    真实链路来源分布 `腾讯财经 10 + 东方财富 9`

### 执行中新发现并修掉的真 bug（都不在原计划里）

- **`source_gate` 短路返回值被写脏**（P0-7）：验证 P0-5 兜底时手工摘除东财，指数栏 **19 张变 63 张**。
  熔断/网络失败路径一直正常，所以此前所有实测都没发现——典型的可变默认值陷阱。
- **`with ThreadPoolExecutor(...)` 让 `result(timeout=)` 形同虚设**：退出 with 块时 `shutdown(wait=True)`
  会把已经"超时放弃"的任务重新等回来，`result(timeout=12)` 实测 **15.65s**。首页必须显式
  `shutdown(wait=False)`（到点就走，掉队请求留在后台自生自灭），再配 `INDEX_HTTP_TIMEOUT=6`
  限制它活多久，避免后台线程堆积。
- **`HttpClient._throttle` 的锁是全局的**：一次完整首页刷新约 11 个请求 = 11 × 0.12s = **1.2s 硬地板**
  （实测 index_cards 恰好 1.20s，长期被误判为网络慢）。
- **`backfill_klines --auto` 一直是空转**：`TASK_WHITELIST` 和 `scheduler.JOBS` 都写 `--auto`，
  但脚本 argparse 里没有这个参数，每天 18:30 只会报错退出。已在 P0-6 补齐参数——
  这类「参数对不上」的静默失败不会体现在任何健康检查里。
- **`verify_system_config.py` 清 `users` 表**（P1-6）：验收套件在业务库跑一次就会清掉全部账号。

### 验收（全部实跑，无一挂起）

| 套件 | 结果 |
|---|---|
| `verify_home_m1` | 81 / 81 |
| `verify_session` | 全通过（时段边界 / 跨时区 / 夏令时 / 日历降级 / DAO / TTL / API） |
| `verify_settle`（新增） | 30 / 30 |
| `verify_p0_6`（新增） | 全通过（区间判定 8 + 端到端 12 + 计划排序 7 + dry-run 3） |
| `verify_p1_1`（新增） | 全通过（DAO 14 + HTTP 18：401/403/400/409/404 边界、重名提示、`alive`/`missing`/`selectable`、一键展开带 compare 全量） |
| `verify_p2_2`（新增） | 全通过（A 退避 / B 降级链 / C NO_PROXY / D 东财全挂 / E 真实链路） |
| `verify_system_config` | 105 / 105 |
| `verify_indicators` | 87 / 87 |
| `verify_contracts` | 19 / 19 |
| `verify_calendar` | 65 / 65 |
| `verify_backtest_async` | 122 / 122 |
| `verify_account` / `verify_xff` | 72 / 44，全通过 |
| `verify_app_split` | **51** 个路由（P1-1 新增 2 条对比组路由后同步清单） |
| `verify_p0_fixes` / `verify_providers` | 全部硬性检查通过 |
| HTTP 冒烟 `smoke_watchlist_http` | 85 / 85 |
| 前端四套 `render-smoke*` | 全部场景通过（`render-smoke` 17/17） |

- **已 rebuild web/worker 固化**，新镜像上复跑关键套件结果一致；`root=200`

### 已知限制（如实标注，非缺陷）

- **1,645 条 1.x 历史预测的结算不改代码，等数据积累**：`backfill_klines --auto` 在调度里连续跑几天、
  `klines` 覆盖到这些预测的标的与日期后，`services/settle.py` 的日线兜底路径会把它们结算掉。
  首批 15 只 / 17,920 行已入库，覆盖从 280 只向 283 个目标标的推进。
- `verify_upgrade.py` 需创建 `zstock_legacy` 库的权限，当前环境不具备（MySQL 1044）。
- **`SF_TEST_ALLOW_PROD=1` 是危险开关**：`require_test_db()` 只做「库名不含 test 就拦」，
  一旦按提示放行，`DELETE FROM users` / 整表清空类操作会在业务库照常执行。
  建议后续给账号级/整表级清理再加一道不可绕过的闸（例如只允许删 `zz_*` 前缀账号）——**未做**。
- **测试隔离性弱**：`prune_bt_runs()` 是**全局**保留策略，`verify_system_config` 的
  「keep=10 删最旧 2 条」断言依赖库里没有其它终态 `bt_runs`，有残留就误报。属测试写法问题，非业务缺陷。
- **调度缺一条启动自检**：现在没有任何机制校验 `scheduler.JOBS` 里的 argv 能否被目标脚本接受
  （`--auto` 空转就是漏在这里）。记为后续建议，**未做**。

---

## [2.0.0-M4 美股行情底座] - 2026-12-10

### 新增（PRD §6.3：美股全量主数据 + 快照 + K线 + 自选，**不含预测**）

范围严格按 §6.3「底座」边界：**美股不进预测流水线**。
`build_hot_map(with_us=True)` 单独取美股热点，**不并进 `build_stock_pool()`**——
后者是 pipeline 输入，塞进去会让系统开始预测美股，超出本轮范围。

- **主数据（`deploy/sync_stock_master.py`）**
  - 东财 `clist` m:105/106/107 三套 fs，**13909 只**（在市 12946）落 `stock_master`
  - `pz` 上限实测 100（传 500 仍回 100），按 `fid=f12&po=0` 代码升序翻页，零重叠
  - 逐页 upsert 不攒内存，0.35s 限速，实测 80s；`--markets` 默认改为 `A,HK,US`
  - ST 是 A 股独有制度，美股 `is_st` 恒 0
- **快照（`services/providers/tencent.py`）**：**美股字段布局独立于 A股/港股**
  - PB 在 `f[51]`（A股 f[46] / 港股 f[58]）、股息率 `f[52]`，东财 detail 逐值交叉验证
  - `currency` 取 `f[35]`（美股独有，港股该位是价格），缺失回落市场制度事实
    （US→USD / HK→HKD / A→CNY）——**市场决定计价货币是制度事实，不是估算值**
- **K线（`services/providers/eastmoney.py`）**：**腾讯 us 通道已退化，改用东财 push2his**
  - 腾讯 `fqkline`/`usfqkline`/`newfqkline`/`kline` **四通道都只回 2 根**；
    同参数 `hk00700` 回 300 根、`sh600519` 回 301 根 → 证明是源退化不是参数错
  - 东财 AAPL **10648 根全历史**，日/周/月**原生周期**（klt=101/102/103）× 三口径（fqt=0/1/2）
  - **必须 `beg=0&end=20500101`**（开区间）：具体日期区间会被服务端 `RemoteDisconnected`
  - `lmt` 被忽略始终返全量，靠上层截断
- **接口口径自证（`app/blueprints/stock.py`）**
  - K线响应新增 `source`（`eastmoney`/`tencent`/`db`）与 `period_mode`
    （`native` 原生 / `aggregated` 日线聚合 / `daily`）+ 中文 `period_mode_label`
  - **美股周/月走原生周期，不能再日线聚合**（否则周线被当日线再合成"月"，时间轴整体错位）
  - 库内回落时 `source=db` 且 `period_mode` 跟着改，不让前端标错口径
- **个股页未预测态（`build/src/main.js`）**
  - 无预测记录回落 `master + quote`，`predicted=false` + note 如实标注
    「暂未纳入每日预测流水线，评分/方向/置信度无数据（不估算）」
  - 渲染主数据 descriptions + 实时快照卡（现价/涨跌/开收/高低/PE/PB/股息/52周/量额/市值/换手）
  - **隐藏整个「历史预测与对账」卡**，不出现综合分/方向/置信度任何字段——**不编造评分**
  - 行情源不可用时 `a-empty`「不展示估算值」，而不是填 0
- **代码校验统一口径（`db.valid_stock_code`）**
  - 全项目唯一入口，`stock.py` / `watchlist.py` 都改用它，不再各写一套
  - 美股允许 `.` `_`（类别股 `BRK.B` / 库内 `BRK_B`），长度 ≤12；其余市场 alnum ≤8

### 修复（6 个真 bug，其中 2 个是存量）

- **[存量·严重] 港股成交额一直虚报 1 万倍**
  腾讯港股 `f[37]` 单位是**港元**（A股是万元），此前按 A 股口径直接当万元展示，
  腾讯控股显示 **52 万亿港元**。港股 00700/09988/01024 三只 + 茅台对照互证后修正。
  **三市场单位对照（东财 f47/f48/f116 逐值交叉验证）**：

  | 市场 | 成交量 f[36] | 成交额 f[37] | 市值 f[44]/f[45] |
  |---|---|---|---|
  | A股 | 手 | 万元（不换算） | 亿元（不换算） |
  | 港股 | 股 | 港元 → /1e4 | 亿港元（不换算） |
  | 美股 | 股 | 美元 → /1e4 | 亿美元（不换算） |

- **[存量] 自选池拒收类别股**：`code.isalnum()` 把 `BRK.B` 判非法 → 改走 `valid_stock_code`
- **`to_tencent_symbol` 不桥接两套代码口径**：东财清单落库用下划线（`BRK_B`，库内 **534 只**），
  腾讯只认点号（`usBRK.B`）。不桥接 → **534 只美股整片取不到行情**。
  反之用户贴 `AAPL.OQ` 也要先剥交易所后缀（`usAAPL.OQ` 回 `pv_none_match`）
- **`fetch_quotes_batch` key 口径不匹配**：用 `q["code"]`（`BRK.B`）建 key，
  调用方按库内 `BRK_B` 取 → 整片 MISS。新增 alias 双向索引，两种写法都命中
- **`_US_EXCHANGE_SUFFIXES` 缺 `AM`**：ARCA 挂牌 ETF（`SPY.AM`/`QQQ.AM`）取不到行情。
  实测后缀集合 `OQ`/`N`/`A`/`P`/`AM`
- **市值二次换算（本轮引入，联调交叉验证时自查修正）**：`f[45]` **本来就是「亿」**，
  我多除了一次 1e4，把 5.12 万亿美元写成 5.12 亿美元。
  **只有成交额需要换算，市值不需要**。已加反面断言防回归

> **`BRK.B` 的点号是股票类别，不是交易所**。见点就切会取成 `BRK`（A 类股，价差千倍）——
> 这类错误不会报错，只会静默给出另一只股票的数据，比崩溃更危险。

### 修复（定时任务漏美股，文档固化时查出）

`--markets` 默认值、`TASK_WHITELIST` 手动重跑 argv、`install-docker.sh` 的 cron 与首装同步
**四处都写死 `A,HK`**。不改的话美股 13907 只主数据会**永远停在首次同步那天**，
退市/改名/新股都不再更新——底座看着能用，数据在悄悄过期。四处统一为 `A,HK,US`，
任务 note 与 README cron 同步更新（三市场实测约 130s）。

### 前端单位与币种（`build/src/main.js`）

- **列头去写死单位**：`成交额(万)` / `总市值(亿)` → `成交额` / `总市值`，
  改为**单元格内随市场标注**（`volume_unit` 副行 + 币种符号 `¥`/`HK$`/`$`）
- **金额自适应进位**：`fmtMoney` 支持「万亿」。腾讯控股 31762 亿港元按「亿」显示是
  `3.18亿`（错 4 个数量级），现在是 `HK$3.18万亿`
- 自选池 `scroll.x` 1750 → 2720（列宽随单位副行增加）
- 股票池币种列 + 同步市场跟随筛选（原硬编码 `'A,HK'`，切到美股仍同步 A/HK）
- K线抽屉标题展示 `source` + `period_mode` 中文标签；美股专属空态提示走东财实时通道

### 验收

- 新增 `deploy/test/verify_us_market.py` **97/97**（测试库造数）
  - 假 HTTP 层**精确匹配 symbol**，未登记一律回 `pv_none_match`——
    错误拼法会真实失败，**不被宽松替身掩盖**（这是本轮最重要的一条测试设计）
  - 合成响应串按真实抓包值构造，`f58=34.61` / `f47=8.98` 作反证：
    若误用港股/A股布局解析美股，断言必炸
  - 覆盖代码校验 / symbol 桥接 / 美股独立布局 / 三市场单位 / K线路由与原生周期 /
    自选全链路 / API 契约（`predicted=false` 时 `latest=None`）
- 新增 `deploy/test/smoke_us_market_http.py` **68/68 + 1 SKIP**（真实端口 + 生产库 + 真实源）
  - 单位与东财 `f47`/`f48`/`f116` **逐值交叉验证**，含两条反面断言：
    「成交额未被虚报 1 万倍」「市值未被缩小 1 万倍」
  - 临时账号 `__smoke_us__` finally 删除，全程只读业务数据
  - **1 项如实 SKIP**：生产自选池当前无美股，该链路由造数脚本覆盖，不假报通过
- 前端 `render-smoke-watchlist.js` 新增 4 个美股场景（约 40 项断言）：
  未预测态不出现评分字段（按 descriptions label 精确判定，**不被 note 原文里的
  「置信度」字样误伤**）/ 缺口声明来自后端 note 原文 / 万亿进位 / `markets=US` 请求
- **回归全绿**：stock_master 82、watchlist 224、home_m1 81、tasks_http 41、
  contracts 19、indicators 87、reports 56、account 72、system_config 95、
  llm_stats 113、xff 44、calendar 65、backtest_async 122 及 providers/app_split/
  session/db_rewrite/p0_fixes/p0_1_guard；HTTP 冒烟 reports 59 / watchlist 85 /
  system_config 16 / llm_stats 57；前端四套渲染冒烟全部场景通过
- **已 rebuild web/worker 固化**，新镜像上复跑 97/97 + 68/68 一致

### 已知限制（如实标注，非缺陷）

- 东财 push2his **有熔断**（连续 5 次失败冷却 120s）。生产每日少量取数不触发；
  全池回测若纳入美股需控速。探针密集请求会触发，期间该 host 全部短路返回 None
- `verify_upgrade.py` 需 `zstock_legacy` 库权限，当前环境不具备
- 美股**不参与预测**（§6.3 范围边界），KOSPI 个股仍待数据源

---

## [2.0.0-M4 报告池迁移与命中率列] - 2026-12-10

### 变更（PRD §7 报告池：路由迁移 + 列表列补充 + 期号联动）

走读结论：报告能力本身齐全（列表/详情/HTML/期号切换都在），但**挂在旧路由 `#/runs`**，
与 PRD 信息架构不一致；列表只有期号/时间/样本/综合分，**看不到这期预测准不准**——
而命中率数据其实一直躺在 `predictions.hit` 里，只是没人聚合。
本轮严格按 §7「保留现有逻辑」的边界做，不碰报告内容与生成链路。

- **命中率聚合（`db.run_hit_stats()` / `db.list_runs_with_hits()`）**
  - 一次 `GROUP BY run_id` 拿全期统计，**不做 N+1**（列表 200 期也只两条 SQL）
  - **三态严格区分，这是本轮最要紧的口径**：
    `hit IS NULL` = **未对账**（t+1 还没到 / 目标日无行情）→ `rate=null`；
    `hit=0` = 对账了没中 → 真 `0.0%`。**没结算不等于全错**，把前者报成 0% 就是编数据
  - **分母是已对账数，不是预测总数**：280 条预测只结算了 8 条，命中率是 `hits/8`，
    不是 `hits/280`。同时给 `pending`（待对账条数）让口径可自证
  - 另给 `avg_pct`（已对账样本平均实际涨跌），无样本时为 `null` 而非 0
  - 非交易日期无预测 → 不在聚合结果里，列表侧走空值兜底显示「无预测」
- **接口（`/api/runs` + `/api/report/<run_id>`）**
  - `/api/runs` 每项补 `hit_stats`（n_pred/settled/hits/pending/rate/avg_pct）
    与三个平铺字段 `hit_rate` / `hit_settled` / `hit_total`（前端表格直接用）
  - 随列表下发 `hit_note` 口径说明，把「分母是已对账数」「未对账不计 0%」写在接口里，
    而不是只写在前端 tooltip —— 换个消费方也不会误读
  - `limit` 收敛到 1..200，非法回落 50、负数落 1
  - 详情接口补 `hit_stats`，**与列表同源同值**（同一个 DAO，不另算一套）
- **前端路由迁移（`build/src/main.js`）**
  - 三处登记同步改：`App.components` / `pageMap` / `app.component()`；
    `menuAlias` 让 `#/reports`、`#/reports/<id>` 都高亮「报告中心」
  - `#/runs`、`#/report/<id>` **保留为兼容别名**，旧书签与外部链接不失效
  - `parseRoute` 先剥 query 再切段 —— 否则 `#/home?run_id=x` 会被当成未知路由
- **报告池列表页重写**
  - 八列：期号（非交易日打标）/ 生成时间 / 执行日 / **大盘判断**（无则「未研判」）/
    综合分 / **样本数**（副行消息数）/ **命中率** / 操作（明细·预测栏·原始报告）
  - 顶部四项概览：报告期的数 / 已对账期 / **整体命中率** / 待对账条数
  - **整体命中率按「条」加权**（Σhits/Σsettled），不是各期百分比简单平均——
    样本量差几十倍时简单平均会严重失真（本轮造数里 41.7% vs 31.3%）
  - 「仅看已对账」筛选 + limit 30/50/100/200
  - 命中率单元格：未对账显示灰字「未对账」+ tooltip 解释 t+1 未到；
    有对账则显示百分比 + `hits/settled` 副文案（带待结算数）
- **期号双向联动**
  - 列表「预测栏」→ `#/home?run_id=<id>`，首页 `loadRuns()` 校验该期存在后自动选中
  - 首页预测栏标题旁「报告明细」→ `#/reports/<当前期>`
  - 详情页「在首页预测栏看本期 / 回报告池」两个入口
- **报告详情页**：概览加「预测命中率」（与列表同源，未对账不假报 0%）与「同期操作」

### 验收

- 新增 `deploy/test/verify_reports.py` **56/56**：造数覆盖命中率全部形态——
  全未对账→null / 部分对账→分母取已对账数 / 全中→100% / **全错→真 0.0** /
  非交易日无预测；列表平铺与 `hit_stats` 一致性；接口契约与 limit 边界；
  **`hit=0` 与 `hit IS NULL` 严格区分**；空库
- 新增 `deploy/test/smoke_reports_http.py` **59/59**：真实端口 + 生产库，
  `/api/runs` 与 `/api/report/<id>` 的命中率与库内 `GROUP BY` **逐值对账**
  （8 期 × 6 字段 + 3 平铺字段）；未登录 401；400/404 语义区分；
  线上 bundle 文案与路由核验。生产库当前 8 期全部未对账（1645 条待结算），
  「真 0%」「部分对账」两种形态生产暂无样本，脚本**如实 SKIP 并标注**由造数脚本覆盖，
  不让空集平凡通过冒充已验证
- 前端 `render-smoke-indicators.js` 新增 5 个场景（`#/reports` 含两轮交互 /
  `#/runs` 兼容 / `#/reports/<id>` 直达 / 未对账期详情 / `#/home` 反向联动），
  四套前端冒烟全绿
- 全量后端回归全绿：reports 56 / llm_stats 113 / syscfg 95 / account 72 / xff 44 /
  backtest_async 122 / watchlist 223 / indicators 87 / app_split / db_rewrite
- web + worker 已 rebuild 固化

### 已知边界

- 命中率依赖 `predictions.hit` 的对账写入，**对账本身未改动**（沿用现有回测链路）。
  生产库当前尚未产生已对账样本，页面上会如实显示「未对账」而非 0%
- §7 明确「报告内容优化项由用户后续提出」（§14 Q8），本轮不做

---

## [2.0.0-M4 LLM 调用统计与引擎来源标注] - 2026-12-10

### 新增（PRD §9.1 模型配置：调用统计 + 降级来源标注）

走读结论：报告 HTML 里早就写了「LLM 研判 / 确定性规则」，但**首页无从取值**——
`runs` 表没有 engine 列，`save_run` 不落、`/api/predictions` 不回；
`engine` 块只活在 1.x 遗留的 `/api/dashboard` 里，2.0 前端零消费。
另一半缺口是 `llm._chat()` **完全没有埋点**，失败只 `log.warning`，
PRD 要的「最近调用时间 / 成功率 / 平均耗时」根本没有数据源。本轮两头都补上。

- **调用埋点与统计存储（`llm.py` + `db.py` + 新表 `llm_calls`）**
  - `_chat()` 用 `time.perf_counter()` 记实测耗时，落库 kind / model / ok / used /
    duration_sec / http_status / error（截断 500 字，不含密钥）
  - **成功率与采用率分开**：`ok` = HTTP 拿到响应；`used` = 输出通过 JSON 与枚举校验、
    真正写进本期结论。`market_narrative()` 校验通过才 `mark_used()`，
    非法枚举 / 非 JSON 一律 `ok=1 且 used=0` —— 这正是「接通了但输出不合规」的真实情形
  - **未配置/未启用不写调用记录**，否则成功率会被大量空跑稀释
  - 埋点整体 try 包住：统计写不进去只记 warning，**绝不影响本期研判**
  - `last_error()` 区分「调用失败」与「输出不合规」，供 pipeline 落降级原因
  - 不复用 `task_logs`：那里粒度是「一次流水线跑」，一期里可能混着研判与多次连通性测试，
    合在一起算成功率会把两个口径搅乱
- **统计 DAO 与接口（`db.llm_call_stats()` + `GET /api/settings/llm/stats`）**
  - 按 kind 分组给次数 / 成功率 / 采用率 / 平均·最大·最小耗时 / 最近调用时间，
    另给 `business` 段（**排除连通性测试**的研判口径）、失败原因 TOP5、最近 10 次明细
  - `days=7|30|90|0`（0 = 全量，上限 365，非法回落 30）
  - **无记录时 `success_rate` / `avg_sec` 返回 `null`**，前端显示「—」，不假报 0%
  - 连通性测试（`_test_llm_connection`）也留痕并返回实测耗时，但 `kind=connectivity_test`
    单独成组，不污染研判成功率
- **引擎来源落库与首页标注（`runs` 加三列 + `run_pipeline.py` + 首页）**
  - `runs` 新增 `engine` / `llm_used` / `engine_note`（走 schema `alter_columns` 节，幂等加列）
  - `save_run` 落三列，`_RUN_FIELDS` 补齐 → `/api/predictions` 真实下发
  - pipeline 三条降级路径各写如实原因：未配置 / 调用失败（带实测错误）/ 输出不合规
  - 首页预测栏标题旁引擎标签三态：`LLM 研判 · <model>`（紫）/ `确定性规则`（蓝，
    附降级原因提示条）/ `引擎未记录`（灰）
  - **历史期与非交易日一律 NULL**，前端显示「引擎未记录」「未研判」，
    **不回填成 rule** —— 那等于替库编数据。非交易日 `market_forecast` 只写
    `engine_note="非交易日未研判"`，不假标引擎
- **设置页统计卡片（`build/src/main.js`）**
  - LLM 配置卡补降级策略说明；新增「LLM 调用统计」卡：启用状态 tag
    （已启用 / 未启用 / 配置不全）+ 四项统计 + 分组明细表 + 失败原因 TOP5 + 最近 10 次调用
  - 最近调用结果三态 tag：已采用（绿）/ 输出不合规（橙）/ 调用失败（红）
  - 明确写出「成功率 = 拿到响应，采用率 = 输出合规被采用，两者差距就是接通了但不合规的比例」
  - 窗口切换 7/30/90/全部；点「测试 LLM 连接」后自动刷新统计（那次测试已落库）
  - 无记录走 `a-empty` 空态，说明「未配置、未启用，或本窗口内没跑过研判」

### 验收

- 新增 `deploy/test/verify_llm_stats.py`：**113/113**
  （schema / 埋点 DAO / 统计口径与窗口 / `_chat` 四种真实路径（假 HTTP 层，不打外网）/
  `market_narrative` 三态与采用标记 / `save_run` 引擎四态落库 / API 契约与鉴权）
- 新增 `deploy/test/smoke_llm_stats_http.py`：**57/57**（真实端口 + 生产库）
  - 统计逐值与库内 `GROUP BY` 对账；连通性测试用必然连不上的本地地址
    （`127.0.0.1:9`）验证失败留痕的真实路径，**不打外网、不产生费用、不改生产 LLM 配置**
  - 自建临时账号 `__smoke_llm__`，finally 删除；只删本轮自己写入的 `llm_calls` id，
    不动生产已有调用历史
- `verify_app_split` 路由基线 48 → **49**（登记新增只读接口）
- 回归全绿：backtest_async 122 / syscfg 95 / account 72 / xff 44 / watchlist 223 /
  indicators 87 / app_split / db_rewrite；真实 HTTP：tasks 41、syscfg 16
- 前端四套冒烟全绿，`render-smoke-indicators.js` 新增 **36 项**断言
  （统计卡片 18 项含测试后刷新、空态 5 项、首页引擎四态 13 项）
- web + worker 已 rebuild 并复验；线上 bundle 含全部新文案

## [2.0.0-M4 任务状态] - 2026-12-10

### 新增（PRD §9.3 任务状态：可观测性页面）

走读结论：后端 `/api/tasks` 与 `/api/tasks/<name>/run` 早已就绪（白名单 + 5 分钟限流），
但**前端零消费**——定时任务跑没跑、成没成、为什么失败，只能进容器翻日志。本轮补上页面。

- **前端任务状态页（`build/src/main.js` 新增 `Tasks` 组件）**
  - 路由 `#/settings/tasks`（PRD §4.1 导航树：配置管理第三块），侧栏归属「规则与研判」，
    设置页系统配置卡片内加入口链接（不做只能靠手输 URL 的隐藏页）
  - **执行记录表**：任务名（中文标签 + 原始名）/ 开始时间 / 状态四态 tag
    （running/succeeded/failed/skipped）/ 耗时（≥60s 换算分钟，running 显示「进行中」）/
    结束时间 / 输出与错误摘要（超 60 字截断，点击弹窗看完整 1500 字，失败标红）
  - **回测队列概览**：pending/running/succeeded/failed 真实计数 + 跳回测管理
  - **手动重跑**：按后端下发的 `tasks` 元信息渲染（不在前端硬编码任务名），
    区分「后台子进程」与「同步返回」；popconfirm 二次确认；
    限流剩余秒数逐秒倒计时并禁用按钮；429/400 的服务端 message 如实展示不静默
  - 有 running 记录或限流未走完时 5s 轮询，否则停（不做无谓请求）；
    支持按任务名筛选与 30/50/100/200 条数切换；空列表给出「未到调度点属正常」说明
- **后端契约补齐（`app/blueprints/backtest.py`）**
  - `whitelist` 此前用 `if v` 过滤，**把 dao 类 `requeue_backtests` 漏掉了**——
    前端按 whitelist 渲染会少一个按钮。改为返回全部白名单
  - 新增 `tasks`（每项 label/kind/note）、`log_labels`（8 个实际写入的任务名中文映射）、
    `cooldown_sec`、`cooldown_left`（按任务的限流剩余秒数），前端文案与禁用态据此渲染
  - 手动子进程任务的 message 首行加 `exit=<code>`，失败时 stderr 优先并合并 stdout
    （原先只截 stdout 尾部，`sync_calendar` 的摘要里只有横幅、看不到结果）
  - dao 类（`requeue_backtests`）同样写 `task_logs`（succeeded + `requeued=N`），
    既留痕又作为限流依据；返回体补 `task_id`
- **限流持久化修复（真实缺陷，本轮联调发现）**
  - 原限流用进程内存字典 `_task_last_run`，而 gunicorn 配了 `--max-requests 10`
    ——**worker 每十来个请求就重启一次，字典随之清零，「5 分钟限流」被无声绕过**
    （多 worker 部署时更是各算各的）。联调中表现为同一断言时绿时红。
  - 改为以 `task_logs` 落库时间判定：新增 `db.seconds_since_last_task(names, within)`
    （走已有 `(task_name, started_at)` 索引取 MAX），删除内存字典；
    `cooldown_left` 与 429 判定统一走库 → **进程重启、多 worker 都不会绕过**
  - 前端文案同步改为「限流以执行记录落库时间判定，服务重启也不会绕过」
- **观测缺口修复（`deploy/sync_calendar.py`）**
  - 该脚本此前**不写 task_logs**，周日 08:15 的定时同步在页面上完全不可见。
    补 `log_task_start/finish`（dry-run 不记），摘要含 markets/written/failed 口径
- **验收脚本自愈（三套真实 HTTP 联调）**
  - 生产 admin 口令已在页面内改过（库是唯一权威，env 口令不再匹配），
    原脚本靠 `SF_ADMIN_PASSWORD` 登录会一律 401。改为**自建临时账号 + finally 删除**，
    绝不重置真实管理员口令；`smoke_tasks_http` / `smoke_system_config_http` /
    `smoke_watchlist_http` 统一此模式
  - `verify_system_config.py` 的 `SF_NEWS_SCHEDULER` 由 `setdefault` 改**强制置 0**：
    容器里该值为 1，`create_app()` 起的常驻拉取线程与 D 段手动 `collect()` 抢
    `_LAST_COLLECT`/`_LAST_REPORT`，导致「新鲜度门槛」等 4-5 项随机失败
  - `verify_backtest_async.py` 的 `clean()` 增删 `manual_*` 任务日志：
    限流改落库判定后，不清上轮记录会让本轮首次触发直接 429
  - `smoke_tasks_http.py` 遇限流窗口未到期时**等窗口自然到期**再触发（打印等待秒数），
    不绕过限流、不跳过验证，保证可重复运行

### 验收

- 新增 `deploy/test/smoke_tasks_http.py`：**41/41**（真实端口 + 生产库；
  队列计数与库内 GROUP BY 逐值比对、子进程真实跑完写回 `exit=0`、限流按任务隔离，
  并**刻意打满 16 个请求触发 worker 重启后复验仍 429**）
- `verify_backtest_async.py`：105 → **122/122**（补 dao 类白名单、tasks 元信息、
  cooldown 下发与按任务隔离、落库限流查询、内存字典已移除、筛选/limit 真实生效等 17 项）
- 前端 `render-smoke-indicators.js`：新增 4 个任务状态场景共 **31 项断言**
  （含手动触发、429 限流禁用、摘要弹窗、筛选交互），四套渲染冒烟全绿
- 回归：account 72 / xff 44 / app_split 全绿 / watchlist 223 / indicators 87 /
  system_config 95 / backtest_async 122；smoke_system_config_http 16 / smoke_watchlist_http 85
- web + worker 已 rebuild 并在运行中的服务上复验通过；线上 bundle 已含新页面文案

## [2.0.0-M4 系统配置] - 2026-12-10

### 新增（PRD §9.2 系统配置：Web 可改 + 全部真实生效）

走读结论：刷新间隔/新闻调度/保留策略全部写死在常量里，数据源故障只能等熔断自愈、
无法手动摘除。本轮落地 `GET/POST /api/settings/system` + 设置页系统配置卡片，
**只收录真正可运行时生效的项**——cron 类时间由宿主机 crontab 管理，只作只读展示，不做假可写。

- **配置存储与校验（`config.py`）**
  - `DEFAULT_SYSTEM` / `SYSTEM_LIMITS`：指数刷新 10s(5–300) / 自选刷新 5s(3–300) /
    新闻拉取 300s(60–3600) / 新闻保留 7 天(1–90) / 回测保留 500 条(10–10000) / 四源开关
  - 落 `data/app_config.json` 的 `system` 节（与 `llm` 节同文件互不覆盖）；
    `load_system_config()` 每次现读文件 → **保存后下一轮请求/调度即生效，无需重启**；
    坏文件/越界/类型错回落默认（坏配置不能让服务起不来）
  - `validate_system_config()` 部分保存语义（只校验提交的键），非法 → 422 + 逐项 errors；
    未知源名/未知配置项（如试图写 cron 时间）一律拒绝
- **五条真实生效链路（不是只存不用的假配置）**
  - 指数：`services/indices.py` 的 `refresh_interval` 取配置（全休市恒 0 语义不变）
  - 自选：`services/watchlist_quotes.py` 的 `next_refresh_sec` 取配置，
    缓存 TTL 联动 `min(3, 间隔-2)`（TTL 必须小于轮询间隔，否则每轮命中旧缓存白拉）；
    空池分支（watchlist/quotes/分组端点）同样按配置下发，不再写死 5
  - 新闻：`services/news.py` 调度线程 sleep、collect 新鲜度门槛、面板
    `refetch_seconds`/`next_fetch_at`、`cleanup_bar_news` 保留天数全部现读配置
  - 回测保留：`db.prune_bt_runs(keep)` 只修剪**终态**任务（pending/running 永不删），
    按 finished_at 倒序保留，子表靠 FK CASCADE；worker 每完成一个任务按配置修剪
  - 数据源开关：`services/providers/base.py` 新增 `source_gate` 装饰器，
    **18 个 provider 公开出口全挂**（东财 10 / 腾讯 5 / 同花顺 1 / RSS 2）；
    摘除 = 出口短路返回约定空值，**不发外网、不重试、不计熔断**（摘除≠故障），
    走既有降级链（备源/缓存 stale/如实标缺口）；RSS 聚合短路时 failed_sources
    如实标「国外 RSS（已手动摘除）」
- **API 与前端**
  - `app/blueprints/settings.py`：GET 回 system/defaults/limits/只读调度表 + 说明；
    POST 登录 + CSRF，422 透传逐项错误
  - 设置页新增系统配置卡片：5 个数值项 + 4 个源开关 + 只读调度表（标注宿主机 crontab
    管理）+ 保存/恢复默认（恢复默认只回填不保存，提示明确）
- **顺带修复**：`watchlist_quotes` TTL 下限由 1 改 0——`QUOTE_CACHE_TTL=0` 是
  「禁用缓存」语义（验收/压测用），旧钳位把它变成 1s 导致 stale 降级断言失效

### 验收（全绿）

- **`deploy/test/verify_system_config.py`（新增，95 项）**：配置纯函数（坏文件回落/
  区间/部分保存/llm 节不丢）+ API（401/403/422 各分支/GET 契约）+ 刷新间隔真实下发
  （含 TTL 联动 spy）+ 新闻门槛与保留天数 DB 实测 + 修剪只删终态/CASCADE +
  18 出口摘除短路（http 全炸桩验证零外网、熔断计数零变化）
- **`deploy/test/smoke_system_config_http.py`（新增，16 项）**：生产服务真实 HTTP——
  改 watch=17/index=23/news=777 后各端点立即下发新值；摘除 ths+rss 后热股池仍出
  数据且 notes 如实标注；finally 恢复原配置
- 回归：verify_account 72 / verify_xff 44 / verify_app_split 48 路由 /
  verify_watchlist 223 / verify_backtest_async 105 / verify_indicators 87 全过；
  四套前端渲染冒烟全过（indicators 冒烟新增系统配置 16 项断言 + 保存/恢复默认交互）；
  smoke_watchlist_http 85/85
- `verify_app_split.py` 增加自播种（guard + 按测试口令重建 admin）：消除对
  account/xff/syscfg 清库顺序与容器生产口令的隐式依赖

## [2.0.0 安全修复：XFF 信任] - 2026-12-10

### 修复（PRD §12.3：伪造 X-Forwarded-For 可绕过登录锁定）

旧实现 `client_ip()` 无条件取 XFF 首段作登录限流 key——攻击者每次请求换一个
伪造 IP 即可无限试口令，5 次锁定形同虚设。

- **`app/security.py`：`client_ip()` 重写为信任链解析**（纯函数 `_resolve_client_ip`）
  - **默认不信任任何 XFF**（`SF_TRUSTED_PROXIES` 默认空）：客户端 IP 一律取 TCP 对端，
    直连部署零配置即安全，伪造头无效
  - 显式配置可信代理（IP/CIDR 逗号分隔）后：对端可信才解析 XFF，
    **从最右往左剥可信跳，取第一个不可信地址**；绝不取最左段（客户端可伪造）
  - 垃圾段丢弃；链全可信/为空/被污染 → 回退 TCP 对端（宁可误伤不可漏防）
  - 非法信任条目跳过并告警，不崩不误信；支持 IPv6
- **`config.py`**：新增 `SF_TRUSTED_PROXIES`（默认空），注释写明各部署形态该填什么
- **部署配套（缺一锁定就失效或误伤）**：
  - `docker-compose.yml` 透传 `SF_TRUSTED_PROXIES`（默认空）
  - `deploy/nginx-forecast.conf` / `nginx-znote-reference.conf`：XFF 改**覆盖式**
    `$remote_addr`（追加式 `$proxy_add_x_forwarded_for` 会保留客户端自带伪造链）
  - `deploy/install-docker.sh` env 模板 + `docs/DEPLOYMENT.md` 新增「XFF 信任」节：
    宿主机 nginx + compose 端口映射场景填 docker 网关（`docker network inspect
    zstock_net` 查 Gateway，如 172.21.0.1，稳妥填子网 172.21.0.0/16）

### 验收（全绿）

- **`deploy/test/verify_xff.py`（新增，44 项）**：纯函数 19 场景（含 IPv6/CIDR 边界/
  链污染）+ API 级锁定不可绕过（默认配置换伪造 XFF 仍 429；可信代理下伪造最左段
  无效、不同真实客户端互不牵连；成功登录清零）+ 配置契约
- 回归：verify_account 72 / verify_app_split 47 全过；rebuild 后真实 HTTP 验证
  （生产服务连错 6 次 + 每次换伪造 XFF：401×5 → 429，再换仍 429）；
  smoke_watchlist_http 85/85 复跑无回归

### 已知边界

- `_login_guard` 仍是模块级内存态（gunicorn 单 worker 多线程下有效；多 worker
  各一份，与拆分前行为一致），重启即清——本次不改存储形态，只修信任链
- 生产经 nginx 反代时需按 DEPLOYMENT.md 配置 `SF_TRUSTED_PROXIES` + 覆盖式 XFF，
  否则所有经代理用户共享网关 IP 的锁定计数（宁可误伤的安全默认）

## [2.0.0-M2 自选池] - 2026-12-09

### 新增（PRD §6.2 自选池 + §6.4 自定义分组，D8 多分组多对多）

走读结论：`watchlist` 相关三表建了但零 DAO、零 API、零前端；股票池页只有主数据列表，
「加自选」无处可加。本轮全部落地，并在真实联调中修复一个**数据口径 bug**（52 周高低复权污染）。

- **schema 与 DAO（`deploy/schema/schema_2_0.sql` + `db.py`）**
  - D8 多对多三表：`watchlist`（本体，不含 group_id）+ `watch_groups`（默认组幂等播种，
    不可删/不可重名）+ `watchlist_groups`（PK(watch_id, group_id)，双 FK 级联）
  - 兜底规则：删组只解关联不删自选；批量移出后无组标的自动回落默认组；删自选级联清关联
  - 添加幂等：重复添加同一 (market, code) 不报错，分组做并集合并、备注保留
- **行情装配服务（`services/watchlist_quotes.py`，新增）**
  - 腾讯批量快照（50 只/批）+ `TtlCache` singleflight；交易时段判定走 `session.any_trading()`，
    盘中 TTL 3s / 前端 5s 轮询，非盘中 TTL 30s / 30s 降频（§6.2.3）；
    外网失败返回上一份快照 + `is_stale=true`，不置空不假数
  - 轻量轮询 `slim_quotes` 只回 16 个价格类字段（§6.2.4），不重拉全量
  - **字段口径三分**（本轮联调发现并修复的核心问题）：
    - 实时价格类 → 腾讯快照（不复权现价）
    - 量比(5/20)、5/20 日涨幅 → 库内 hfq 日线（**比值类，复权无关**，T-1 口径如实标注）
    - **52 周高/低/位置 → 前复权**：港/美股用腾讯快照 f[48]/f[49]；A 股快照该字段是涨跌停价
      （P0-5 已修），改走东财单只详情 `f174/f175`（`eastmoney.fetch_week52`，新增），
      10min 单只缓存 + 并发度 4；取不到给 null 显示 —，**绝不拿库内 hfq 值顶替**
  - 修复依据（实测）：库内 68291 行 K 线全为 hfq，茅台接口曾同排展示现价 1519.62 与
    「52 周高」10430.007（hfq），不可比；hfq→现价换算因子在 250 根内分段变化
    （6.394~7.171，236 个不同值），换算低点误差 12.5%，否决；东财 f174/f175 与腾讯
    qfq K 线 250 日 max(high)/min(low) 逐值吻合（茅台 1539.976/1151.01、格力 41.4/34.27、
    腾讯控股 633.7/333.0、汇丰 168.133/102.727），采用
- **东财 provider 修正（`services/providers/eastmoney.py`）**
  - 实测推翻旧注释「延时域名只代理 clist、stock/get 返回空」：`push2delay/push2delay2` 上
    `stock/get` 正常，详情接口补 host 降级链（52 周是日级统计量，延时 15min 不影响其值；
    f43 现价仍必须走腾讯实时）
  - 美股 secid 按交易所后缀映射：`.OQ→105`（纳斯达克）`.N→106`（纽交所）`.A/.P→107`；
    无后缀给三所候选依次试（BABA 在纽交所，105 取不到）
  - 批量接口（clist/ulist.np）上 f174/f175 是别的字段（实测返回 -31949760.0 等脏值），
    52 周只能逐只 `stock/get`，故做单只缓存而非批量
- **API（`app/blueprints/watchlist.py`，新增，12 条路由）**
  - 自选：GET 列表（含行情装配 + 分组 + 预测联动）/ GET quotes 轻量轮询 / POST 添加（幂等合并）/
    PATCH 备注排序分组 / DELETE 单条 / POST batch（delete / add_to_group / remove_from_group，
    移出后无组回落默认组并回报 fallback 数）
  - 分组：GET 列表 / POST 新建 / PATCH 重命名排序 / DELETE（默认组 400）/ GET …/stocks 组内个股
  - 全部写操作过登录 + CSRF；参数校验失败 400 带具体原因
- **前端（`build/src/main.js`）**
  - 股票池页三 TAB：股票池 / 自选池（`#/pool/watch`）/ 自定义分组（`#/pool/groups`），URL 联动
  - 自选池表格 24 列全字段 + 排序 + 行内备注即点即改 + 批量操作 + K线抽屉 + 预测联动标签；
    自动刷新开关 + 倒计时 + 非交易时段降频标签 + stale 降级标黄；
    52 周三列悬停 tooltip 标注前复权口径与真实来源（`w52_source`），缺口如实提示无数据
  - 分组管理：新建/重命名/上移下移/删除（popconfirm 说清「自选保留 + 回落默认」）、
    展开行内嵌自选池组件按组过滤；股票池行内与个股详情页「加自选」弹窗（D8 多选分组）
  - 口径说明栏：涨速无可靠数据源（如实标缺口）· 52 周前复权 · 量比/5日20日涨幅库内 T-1

### 修复（本轮联调/冒烟抓出的真实问题）

- **52 周复权口径污染**：见上「字段口径三分」——展示层曾把 hfq 极值与不复权现价同排，
  位置% 是 T-1 自算值与现价无关；现三列同源前复权，位置% 用现价实时计算
- **antd-vue 4.x Table 不支持 `:expandable` 对象**：分组展开行须用扁平
  `:expandedRowKeys` + `@expand`，对象写法静默失效
- **`zh_CN` locale 缺失**：补 `<a-config-provider :locale="zhCN">`，分页/弹层文案不再英文

### 验收（全绿）

- **`deploy/test/verify_watchlist.py`（新增，223 项）**：test 库 + test client，
  DAO 幂等/多分组/删组回落/批量各分支/API 全路由/行情降级/52 周取源分流与缓存
- **`deploy/test/smoke_watchlist_http.py`（新增，85 项）**：**真实运行服务 + 生产库 +
  真实腾讯/东财行情**的 HTTP 联调（A~F 六段 + Z 清理），52 周值与东财独立取值逐值交叉核对，
  try/finally 保证清理并复核三表回到基线（残留均为 []）
- 回归：verify_indicators 87 / verify_backtest_async 105 / verify_app_split 47 /
  verify_providers 全通过；前端 render-smoke-watchlist（含 52 周口径与来源 tooltip 场景）/
  render-smoke 13 / render-smoke-m2m3 / render-smoke-indicators 全绿
- rebuild 镜像后复跑真实联调 85/85，healthz 正常

### 已知边界（如实标注，不假实现）

- 涨速无可靠免费数据源，列保留但恒为 null（—）
- A 股 52 周依赖东财单只详情接口，push2 有 IP 级限流（RemoteDisconnected），
  已做延时域名降级 + 10min 缓存 + 并发度 4；仍取不到时该标的三列为 null，不用 hfq 顶替
- 量比/5日20日涨幅为库内日线 T-1 口径（库内无当日日线），前端已标注
- 库内美股主数据仅 1 条（AAPL），美股自选依赖手动输入代码，主数据同步待补

## [2.0.0-M3 指标版本管理] - 2026-12-09

### 新增（PRD §8.1：参数编辑 + 校验 + 版本快照 + 回滚 + 回测绑定，M3「可复现」的硬依赖）

走读结论：`indicator_versions` 表建了但零 DAO、保存无校验、`indicators.py` 全硬编码、
规则权威源在文件、`bt_runs.indicator_version_id` 永远 None——「可复现」是空话。本轮全部落地。

- **`indicator_params.py`（新增，参数定义与校验的单一源，纯函数零 DB 依赖）**
  - 两组参数：`technical`（11 项技术指标）/ `rule`（43 项分析规则阈值）
  - 每个参数带 `label/group/min/max/step/impact`，前端据此生成表单与影响提示，
    不在前端重复维护参数表（两份定义必然漂移）
  - `validate_params`：未知 key 报错、缺失补默认（部分保存语义）、类型区间（bool/字符串/nan/inf 拒绝）、
    `ma_periods` 严格升序去重（1-8 个）、macd_fast<slow、vol_short<long、bands 阈值严格降序、
    三层权重和=1（±1e-6）、13 组阈值单调性（dir_bull>dir_bear、val_pe_expensive>fair>cheap 等）
  - 模块级自检：META 键集合与 DEFAULT_RULES / DEFAULT_TECH 强制一致
- **版本 DAO（`db.py`）+ 指标 API（`app/blueprints/indicators.py`，5 条路由）**
  - 保存=插入不可变快照行（`v{n}`，UNIQUE(kind,version) 兜底防并发重号），同事务原子切换 active；
    回滚=切 `is_active`，不复制内容，历史链完整；记录修改人（登录用户名）/时间/备注
  - `GET /api/indicators`（两组 meta+defaults+params+active）、`GET …/versions`（轻量列表，
    不带完整 params 防响应膨胀）、`GET …/versions/<id>`（完整快照）、`POST /api/indicators`
    （校验失败 422 + errors 数组）、`POST …/activate`（回滚）、`POST /api/indicators/validate`（只校验不落库）
  - 首启幂等播种：rule 组以 `config.load_rules()` 文件值为种子（1.x 自定义阈值不丢），
    非法遗留值回落默认并留痕，绝不把坏参数播进库
- **权威源迁移（`config.py`）**：`load_rules()` 读序改为「库 active 版本 → data/rules_config.json → DEFAULT_RULES」，
  文件降级为无库兜底镜像；`save_rules` 校验失败抛 ValueError（设置页 422 透传具体原因）、
  保存=新版本+镜像文件；`reset_rules`=用默认值建新版本（保留历史链，可再回滚）
- **`indicators.py` 参数化**：`resolve_params`（显式传入 > 库 active > 默认，无库静默回落）；
  `compute_all/compute_series` 接受 tech_params，均线键 `ma{p}` 动态生成；
  **口径一致性硬约束**：`rsi_series(v,p)[-1] == rsi(v,p)`（Cutler 简单平均）、kdj 委托 kdj_series；
  默认参数下行为与改造前逐值一致
- **`analysis.py` 规则注入**：`rules_override()` contextmanager + ContextVar（gunicorn 多线程下
  任务间互不串扰，不用全局变量）；`score_technical` 按 `ma_periods` 动态取权重键；
  `analyze_stock/forecast_market` 一次取参贯穿计算与打分
- **回测绑定与快照冻结（§8.1.3，`backtest.py` blueprint + `services/backtest_runner.py`）**
  - 创建时校验 `indicator_version_id`（不存在/非整数/跨组报错，不再静默落 None），
    缺省绑当前 active rule 版本；`bt_runs.indicator_snapshot_json` 冻结创建时刻
    technical+rule 完整参数与两组版本号，落库即不可变
  - 执行期经 `rules_override` 注入快照 rule 阈值；meta 记录 `indicator_versions`；
    详情/列表 LEFT JOIN 带真实版本号；`bt_compare` 差异归因纳入 `indicator_version`
  - 口径如实说明：快照保证**分析层规则**可复现；ma/rsi 策略信号只依赖任务级 params 与
    固定指标口径（Cutler 等，口径本身不可配），策略参数本就随任务落库
- **前端（`build/src/main.js`）**
  - 指标管理页 `#/backtest/indicators`：两组 TAB、按 group 聚类表单（int_list 逗号文本 /
    bands JSON / 数值）、ⓘ 影响提示、版本备注、保存/恢复默认、版本历史表
    （生效中标签 / 回滚 popconfirm / 查看快照 Modal）
  - 新建回测弹窗增「指标参数版本」下拉（默认当前）+ 快照说明；任务详情展示真实版本号
    与「快照已冻结」（替换原「未绑定（指标管理未上线）」占位）；对比差异表增「指标版本」行
  - 设置页增迁移提示：完整编辑/版本/回滚入口在指标管理，不再让用户手改服务器 JSON
- **schema**：`indicator_versions` 增 `created_by`；`bt_runs` 增 `indicator_snapshot_json`
  （alter_columns 段幂等补列，既有库升级不丢数据）；Dockerfile 登记 `indicator_params.py`

### 验收

- **`deploy/test/verify_indicators.py`（新增，87 项全绿）**：版本 DAO（播种幂等/active 唯一/
  activate=False 不抢位/回滚不复制内容）→ 权威源迁移（库 active 存在时文件不参与）→
  校验 422 各分支 → API 全路由 → 快照冻结（显式绑定/缺省绑定/跨组拒绝）→
  **可复现：改参+回滚后重跑同任务，metrics+equity+trades 逐点一致**（M3 验收标准）→
  rules_override 注入生效且退出还原 → 对比归因 → 设置页链路（rules-only 保存不清空 LLM 配置）
- `verify_app_split.py` 路由基线 35 → **40**（指标管理 5 条），实测 40/40 无缺失无多余
- `verify_backtest_async.py` 回归 **105 项全绿**（绑定链路不破坏既有回测）
- 前端三层验证：esbuild 预编译模板 15 处 0 失败；`render-smoke-indicators.js`（新增 7 场景）+
  `render-smoke-m2m3.js` + `render-smoke.js` 13/13 全绿
- **真实联调（本地 compose rebuild，非 mock）**：生产库首启播种 technical v1 / rule v1 →
  登录 → 非法权重 422（原因透传）→ 保存 rule v2（dir_bull 66）→ v2 下建任务绑定 id=3 →
  回滚到 v1 → **重跑该任务结果逐点一致、快照仍冻结 66** → 联调任务与临时凭据文件已清理

### 已知边界（如实标注）

- technical 快照目前冻结的是「分析层技术指标参数」；ma/rsi 策略的快慢线/周期由任务级
  params 单独指定（PRD §8.2.2 表单口径），不受 technical 版本影响——影响提示已写明
- 历史任务（快照列上线前创建）无快照，详情如实显示「未绑定（历史任务）」，不伪造版本号

## [2.0.0-M2/M3 前端] - 2026-12-09

### 新增（股票池页 + 回测任务页/对比视图：把 M2/M3 已验收的后端能力接到界面）

走读结论：M2 股票池 API 与 M3 异步回测后端全绿，但 bundle 里 `pool/stocks`、`backtest/runs`
出现次数为 0——用户只能靠 curl 使用。本轮补齐前端，**后端零改动**。

- **股票池页 `#/pool`**（PRD §6.3，侧栏新增「股票池」）
  - 热门 / 全部 TAB + 市场筛选（A股含北交所 / 港股 / 美股）+ 含停牌退市开关
  - 搜索框 300ms 防抖边打字边搜（代码/名称/拼音首字母/行业四路，走本地库）；
    搜索模式后端不分页 → 前端禁用分页并如实展示 `truncated`（"命中过多，仅显示前 N+ 条"）
  - 行内：ST 标签、热度名次 + 来源（hot_source）、停牌/退市状态；点行开 K 线抽屉（复用 KlinePanel）
  - 「同步主数据」按钮 → `POST /api/pool/sync`（429 限流文案直接透出），
    触发后每 10s 轮询 `/api/pool/stats` 直到同步结束再刷新列表
  - 主数据覆盖表：各市场 total/active/suspended/delisted/hot/st/拼音覆盖/最近同步
  - **自选 TAB 不做假入口**：watchlist 后端未实现（M2 缺口），页面不出现该 TAB
- **回测任务页 `#/backtest`**（PRD §8.2，替换原同步回测页为主入口）
  - 任务列表：状态标签 + running 进度条 + failed 原因（tooltip 全文）、累计收益/回撤/夏普/耗时，
    状态/类型筛选 + 分页；有 pending/running 任务时 5s 自动轮询，全部终态即停
  - 新建弹窗：单标的（SH/SZ/BJ/HK + ma/rsi/pred 参数）/ 全池（weighted 对照），
    区间、初始资金、佣金、印花税、滑点、止损全字段；后端 400 的具体原因原样展示
  - 删除：popconfirm 确认；running 任务禁用删除（与后端 409 口径一致）
  - 勾选 2–5 个「成功」任务 → 对比视图（非成功行 checkbox 禁用）
- **任务详情 `#/bt/<id>`**：指标卡（累计/年化/基准/超额/回撤/夏普/Calmar/交易/胜率/盈亏比）、
  净值曲线（策略 vs 买入持有，归一化 %）、参数快照（含 universe、费率、指标版本——
  未绑定时如实显示「未绑定（指标管理未上线）」）、单标的交易明细（服务端分页 50/页）、
  全池分标的表（有效信号/预测、策略/基准/超额、胜率）；pending/running 3s 轮询，终态即停
- **对比视图 `#/bt/compare/<ids>`**（PRD §8.2.4）：指标横向表（差异行标「差异」）、
  参数/区间差异归因表（只列实际不同字段，来自后端 diffs）、净值曲线叠加
  （日期轴取并集、各自归一化、connectNulls 处理区间不齐）
- **旧版兼容**：原同步回测 + 命中率对账页整体保留，迁至 `#/accuracy`，
  页头加「前往新版回测任务」链接；`#/bt` 无 id 时回落任务列表
- 路由：`parseRoute` 支持 `bt/compare/<ids>` 三段解析；`menuAlias` 让详情/对比页
  侧栏高亮与面包屑归属「回测与准确率」；api 客户端补 `del()`

### 验收

- **`build/test/render-smoke-m2m3.js`（新增，6 场景 41 项全绿）**：jsdom 挂载真实 bundle，
  覆盖 #/pool（含拼音搜索交互）、#/backtest（含新建弹窗交互）、#/bt/12 单标的详情、
  #/bt/13 全池详情、#/bt/compare 对比、#/accuracy 旧版页；
  canvas 用 no-op 2d context 桩（jsdom 无 canvas 实现，返回 null 会让 echarts.init 抛错——
  这是测试环境限制而非应用缺陷，首页冒烟不受影响因其不触发图表）
- 首页冒烟 `render-smoke.js` 13/13 回归通过；esbuild 预编译模板 14 处 0 失败
- **真实后端联调（本地 compose，非 mock）**：登录 → pool/stocks hot=279、拼音 GZMT 命中贵州茅台、
  pool/stats 五市场覆盖 → 创建 MA5/20 与 MA10/30 两个真实任务 → worker 消费 succeeded
  （0.15s，equity 251 点 / trades 7 笔）→ compare 返回 diffs={fast:[5,10],slow:[20,30]} →
  DELETE 清理，列表归零
- 新 bundle 已 `docker compose cp` 进本地 zstock-web（生产部署需 rebuild 镜像，静态资源是 COPY 进镜像的）

### 已知边界（如实标注，不做假实现）

- 美股主数据仅 1 条（cron 默认只同步 A,HK），美股筛选可用但列表近乎空——属 M2 后端待办
- 指标版本绑定显示「未绑定」：indicator_versions 管理未上线（M3 缺口），前端不伪造版本号
- 对比组保存（bt_compare_groups）无后端 API，本轮对比为即时视图，不落库

## [2.0.0-M4 账号] - 2026-12-09

### 变更（登录口令从环境变量改为数据库持久化）

原来口令只在环境变量里：改密码要动 `.env` + 重启容器，而 web / worker / cron
三个入口各读一次，改一处漏一处就会出现"到底哪个密码生效"。现在**库内 `users` 表是唯一权威**。

- **`users` 表**（`deploy/schema/schema_2_0.sql`）
  - `password_hash` 存 **werkzeug `pbkdf2:sha256`**（每账号独立 salt），明文只在播种那一刻从环境变量读一次
  - `is_active`（禁用保留账号）、`must_change`（首启播种置 1，提示改密）、
    `last_login_at`、`created_at` / `updated_at`
- **`db.py`**：`get_user` / `upsert_user` / `set_user_password` / `set_user_active` /
  `touch_user_login` / `list_users`（**不含哈希**）/ `count_users` / `check_password`
  - `ensure_admin_user()` 返回四种状态：`created` / `exists` / `weak` / `empty`
  - **播种语义**：库空才用环境变量建号；库里已有账号时**环境变量一律不动库**
  - 弱口令（< 8 位）**拒绝播种**——否则等于把弱口令直接推上生产
  - `init_db()` 末尾自动播种，web / worker / cron / 验收脚本不必各自记得建号
- **`app/security.py`**：去掉模块级 `_PASSWORD_HASH`（进程内单例，多 worker 各一份），
  改为每次查库：`verify_login()`（返回失败原因）、`change_password()`、
  `check_password_strength()`（长度 / 常见弱口令 / 字符单一）
- **`app/blueprints/auth.py`**：登录走 `verify_login`；
  - `GET /api/account`：当前账号信息（不含哈希）
  - `POST /api/account/password`：改密（登录 + CSRF，验旧口令、强度、与旧口令不同），
    成功后**不踢当前会话**（否则刚改完就被登出）
  - 登录响应与 `/api/me` 增加 `must_change_password`
- **`config.validate_security()`**：不再因环境变量缺失就 `SystemExit`——
  口令已在库里的老部署升级上来时，退出等于把人锁在门外。改为记日志，
  真正的兜底在 `db.init_db()`（库空 + 无环境变量时记 error，登录失败并说明原因）
- **`webapp.py`**：模块级 `db.init_db()`。`create_app()` 刻意不碰 DB（验收脚本反复建 app），
  而登录现在依赖 `users` 表存在，所以入口这层必须补上，否则"只起 web 不起 worker"时会缺表 500

### 安全细节

- **不泄露账号是否存在**：不存在的账号与错误口令返回**同一文案**；
  只有"库内一条账号都没有"时才解释是未初始化（那是部署问题，不是输错）
- **账号禁用单独提示**（403）：否则管理员会以为是记错密码而反复重试
- 改密接口强制验旧口令 + 新口令强度，且拒绝与旧口令相同
- **哈希损坏/为空一律不放行**（`check_password` 不抛异常、不返 True）

### 验收

- **`deploy/test/verify_account.py`（72 项全绿）**：schema 契约 / 播种四态 /
  环境变量不覆盖库内口令 / DAO 全覆盖 / 哈希（非明文、salt 唯一、坏哈希不放行）/
  登录五分支 / 改密四类校验 + 旧口令失效 / API 鉴权与 CSRF / 账号枚举文案一致性
- 路由基线 33 → 35（`verify_app_split.py`）
- 全量回归 10 个脚本全绿

## [2.0.0-M3] - 2026-12-09

### 新增（异步回测：建任务 → worker 执行 → 结果持久化 → 可对比）

回测从「同步 HTTP + 5 分钟内存缓存」改为「任务队列 + 独立 worker」。
价值不在更快，而在**可回溯**：每次回测的参数快照、曲线、交易明细都留在库里，
可以横向对比、可以复现，而不是算完就随进程内存消失。

- **`services/backtest_runner.py`**：执行器，**只算不写**
  - 输入 `bt_runs` 一行 → 输出 `{metrics, equity, trades, per_stock, meta}`
  - 同一套逻辑可被 worker / CLI / 验收脚本直接调用，不必启队列
  - 单标的与全池共用一套指标口径（都走 `backtest.backtest()` 的 stats），
    避免"单标的看一套数、全池看另一套数"
  - `_safe()` 把 inf/nan 洗成 `None`：`bt_metrics` 是横向对比的数据源，
    落 inf 会让 jsonify 输出非法 JSON（`Infinity`），浏览器 JSON.parse 直接抛错
  - 失败一律抛异常由 worker 捕获落 `bt_runs.error`，**不吞异常**
- **`worker.py`**：常驻消费者（compose 里的 `zstock-worker`）
  - 队列用 MySQL 表而非 Redis：`SELECT … FOR UPDATE SKIP LOCKED`（MySQL 8.0）
    已能保证多 worker 不抢同一条任务，不为一个队列再引一套 Redis
  - **进度真实回写**：全池回测把 10–85% 按标的推进，节流写库（每 2% 或 5 秒），
    前端看到百分比而不是无限转圈，也不会刷爆 MySQL
  - **崩溃自愈**：启动时 `requeue_stale_bt_runs` 把 `running` 超时任务重新排队，
    否则一次 OOM 就让任务永久卡在 running
  - **心跳可见**：每轮写 `task_logs` 的 `worker_heartbeat`，系统状态页据此
    判断 worker 是活着还是死了——"队列有任务但没人处理"必须能被看见
  - `--once` / `--max-jobs` / `--interval`，CI 与验收可一次性跑完退出
- **`app/blueprints/backtest.py`** 重写：8 条异步路由
  - `POST /api/backtest/runs`（201，参数校验每类错误都给具体原因，队列满 429）
  - `GET /api/backtest/runs`（status/type/page/page_size）
  - `GET /api/backtest/runs/<id>`（params/universe 已解析）、`/equity`、`/trades`、`/per-stock`
  - `DELETE /api/backtest/runs/<id>`（running 状态 409，避免 worker 写结果时外键失败）
  - `POST /api/backtest/compare`（2–5 组，返回 runs/equity/diffs 三段）
  - `MAX_ACTIVE_RUNS=5`：worker 单并发消费，堆太多只会让用户等更久、OOM 风险翻倍
  - 同步接口 `/api/backtest/pool`、`/api/backtest/stock/...` 保留为兼容层
- **`GET /api/tasks` + `POST /api/tasks/<name>/run`**（PRD §9.3 可观测性）
  - 白名单 → 固定 argv，**绝不把前端字符串拼进命令行**
  - `run_pipeline` / `sync_calendar` / `sync_stock_master` 起子进程，
    `requeue_backtests` 直接调 DAO；手动触发 5 分钟限流
- **`db.py`**：13 个 `bt_*` DAO
  - `claim_next_bt_run`（SKIP LOCKED）、`update_bt_progress`、`finish_bt_run`
  - `save_bt_result`（同一事务、**先删后写**，允许重跑）、`bt_compare`（只列实际不同的字段）
  - `requeue_stale_bt_runs`、`get_predictions_for_backtest`

### 新增（`docker-compose.yml` 的 worker 服务）

- 共用 web 镜像，`command: ["python","worker.py"]`，`mem_limit: 700m`，
  独立于 web 的网络别名，不挂代理（内网直连 MySQL）
- 容器代码是 COPY 进镜像的：改 `.py` 必须 `docker compose build web` 才生效，
  `exec` 进去跑的还是旧代码

### 修复（全池组合口径：两个会给出错误结论的缺陷）

实测跑全池任务得到「成功 / 收益 0.00%」，但同批标的中 5 只有效标的实际做出
+0.62% 到 +26% 的收益。查下去是两个独立的坑：

- **「信号全落最后一根 K 线」被当成成功**：库里只积累了一天的预测时，
  所有预测的有效 bar 都是最后一根，`pred_positions` 严格无未来函数
  （第 t 根生效、第 t+1 根开盘成交），于是**一次成交都不会发生**，
  组合曲线是一条水平线、指标全是 0。报成"成功"等于告诉用户"跟预测操作收益 0%"。
  → 新增 `backtest.tradable_signals()` 统计真能成交的信号数，
  为 0 时**明确报错**并给出补救建议（积累多期预测历史）
- **等权 sleeve 把资金摊给了僵尸标的**：279 只候选里 274 只没有可成交信号，
  各占 1/279 的资金整段空转，组合收益被稀释到 0.01%。
  数字上是"等权"，实际上是"策略好坏看不出来"，比不报还糟。
  → 组合**只按「有可成交信号」的标的分配资金**；
  `bt_per_stock` 新增 `n_signals` 列（与 `n_preds` 的差值是无效信号数），
  `meta` 区分 `n_stocks`（进组合）/ `n_candidates`（候选）
- **组合 `n_trades` 恒为 0**：`_curve_stats` 不产出该字段，横向对比会显示
  "这个策略一笔没做"——那是谎报。→ 从各 sleeve 汇总真实成交笔数；
  胜率/盈亏比在组合层无定义，保持 `None` 不编造

### 修复（首页指数涨跌方向）

- 极小涨跌的百分比被数据源四舍五入成 `0.0`（上证 -0.01 点 / 3639.59 = -0.0003%），
  但涨跌额仍带符号，前端按 `change_pct` 着色会**把微跌画成红色**
  → `services/indices.py` 在展示层用 `change` 兜底方向，pct 归零时补最小精度 ±0.01

### 变更（schema）

- `bt_per_stock` 新增 `n_signals INT`（可成交信号数）；
  `tables` 与 `alter_columns` 两段同步，`db_schema.ensure_schema()` 幂等执行

### 验收

- **`deploy/test/verify_backtest_async.py`（105 项全绿）**
  - A 队列 DAO：状态机、SKIP LOCKED 不抢同一任务、进度、`requeue_stale` 自愈
    （只收老任务、不动刚开跑的）、列表过滤、删除级联
  - B 执行器：ma/rsi 成功路径、指标结构、inf-nan 清洗、calmar 口径、
    进度回调递增、K 线不足、参数非法、未知策略/类型、非法 json 不崩
  - C pred「假成功」守卫：无预测、信号全落末根、`tradable_signals` 三态
  - D 全池组合口径：只按有效标的等权、`n_signals < n_preds`、
    组合 `n_trades` 汇总、初始净值 = init_cash
  - E worker：进度节流与 99 上限、`run_one` 成功/失败落库、心跳写 `task_logs`
  - F API：登录/CSRF、5 类参数错误分支、201、队列满 429、404、running 409、
    compare 三段结构与 diffs 归因、`/api/tasks` 白名单与限流
  - 夹具自造（正弦走势 K 线 + 可控历史预测），不依赖真实行情，数值断言确定

## [2.0.0-M2 底座] - 2026-12-08

### 新增（stock_master 全量个股主数据：M2 股票池搜索 / M3 回测标的的共同底座）

- **`deploy/sync_stock_master.py`**：东财 `clist` 分页拉全市场清单，幂等 upsert
  - 实测量：A 股 5935（沪深京，在市 5580）、港股 2932（在市 2687），全量 90 页约 47s
  - **按代码升序翻页**（`fid=f12&po=0`）：按价格排序会随行情变动导致翻页错位丢股
  - 单页 `pz` 实测上限 100（传 500/1000 仍只回 100），所以必须自己翻页
  - 逐页 upsert（不把 2 万行攒内存），`PAGE_SLEEP=0.35s` 礼貌限速
  - 每市场统计覆盖度，覆盖 < 95% 或存在失败页时**拒绝标记退市**并告警
- **`services/pinyin.py`**：汉字 → 拼音首字母，零依赖（GB2312 区位码 23 段边界法）
  - 实测准确：贵州茅台→GZMT、宁德时代→NDSD、TCL科技→TCLKJ、*ST海航→*STHH、
    招商银行→ZSYX、长江电力→CJDL（多音字按 GB2312 排序读音）
  - 不引 `pypinyin`：为单个功能背 10MB 词库 + 一个额外依赖不值
  - GBK 编不出来的扩展区字符**返回空不猜**
- **`app/blueprints/pool.py`**：股票池 API（PRD §6.3.4）
  - `GET /api/pool/stocks?market=&hot=&q=&page=&page_size=&sort=&order=&status=`
    → `{total, page, page_size, items, sync_at, syncing}`；搜索额外回 `query` / `truncated`
  - `GET /api/pool/stats` → 各市场 total / active / suspended / hot / st / with_pinyin / last_sync
  - `POST /api/pool/sync` → CSRF + 1 次/10min 限流，后台线程执行，立刻返 202
  - **读取路径只查本地库**：实测搜索 46–85ms、列表 45–58ms，远低于 PRD 的 P95 < 300ms
- **`db.py` DAO 扩展**：`search_stocks` 加拼音路、`list_stocks`（分页 + sort 白名单）、
  `count_stocks`、`mark_delisted_by_sync`、`stock_master_stats`；
  `_market_clause` / `_status_clause` 让 market 可传序列（A 股 = SH+SZ+BJ）、status 可传 `all`

### 变更（schema）

- `stock_master` 新增 6 列：`name_pinyin` / `name_en` / `lot_size` / `is_st` / `hot_source` / `synced_at`
- 新增索引 `idx_sm_pinyin`（拼音前缀搜索）、`idx_sm_market`（按市场取热点/状态）
- 全部走 `@section: alter_columns` + `@section: indexes`，老库由 `ensure_schema()` 幂等补齐

### 修复（数据口径）

- **东财 clist 包含已退市标的**（实测 A 股每页约 20 条无报价，如 `PT金田A` / `国华退` /
  `ST星源`）。"出现在清单里"不等于"在市"，所以拉取时带 `f2` 判报价：
  无报价 → `status='suspended'`，默认列表与搜索都排除，`?status=all` 才可见。
  不做这个区分，股票池"全部"TAB 会混进上千只退市股
- **`is_hot` 是全覆盖语义**：`upsert_stock_master` 对热点字段直接 `VALUES()` 覆盖，
  所以同步脚本在热点池拉空时**必须中止整轮**（已加护栏 + 验收断言），
  否则一次源故障就会把股票池默认列表清零
- 英文名 / 行业 / 每手股数 / 上市日 取不到时用 `COALESCE(VALUES(x), x)` 保留原值，
  不被本轮 NULL 洗掉

### 验收

- `deploy/test/verify_stock_master.py`（新增，82 项全通过）：
  A 拼音逐条核对 + 生僻字不猜；B 6 列 2 索引真实存在；
  C DAO（幂等 / COALESCE / 热点可清零 / 四路搜索命中 / 代码前缀优先 / A 股口径含北交所 /
  status 过滤 / 分页不重叠 / 非法 sort 回落 / 退市标记只标未出现的）；
  D API（匿名 401 / page_size 收敛 / 非法市场 400 / 搜索 total 不截断 / CSRF 403）；
  E 护栏（热点池空必须抛错中止、分页失败不得调退市标记、无报价落 suspended）
- `verify_app_split.py` 路由基线 22 → 25 条
- 全量回归 9 个脚本全绿：contracts 19 / calendar 65 / M1 80 / stock_master 82 /
  session / p0_1_guard / db_rewrite / p0_fixes / app_split

### 部署

- `install-docker.sh` 新增第 8 步「同步全量个股主数据」（失败不阻塞部署），后续步骤顺延至 14
- cron 新增每日 `08:00` 主数据同步（开盘前跑完，不干扰 22:00 分析流水线）

## [2.0.0-M1] - 2026-12-08

### 新增（首页三栏：指数栏 / 消息栏 / 预测栏，PRD §5）

- **首页替代原仪表盘**（`#/home` 为默认落地；`#/dashboard` 保留为兼容别名，无 hash 也落首页）：
  三栏各自独立请求与渲染，互不阻塞（PRD §1.4）
- **指数栏** `GET /api/market/indices?regions=a_shares|hk|us|asia|europe`
  - 19 个全球指数卡片，字段按 PRD §5.1.2 补齐：市场状态标签、今开、昨收、涨跌额/幅、成交额、更新时点
  - 状态来自 `services/session.py` 状态机，**逐个指数映射到所属市场**（亚太/欧洲混着 7 个时区，不能按区域一刀切）
  - 更新时点为**交易所行情时间**（东财 `f124` Unix 秒 / 腾讯 `f[30]` 市场本地时间），取不到才回退抓取时点并用 `quote_time_source` 明确区分
  - `refresh_interval`：任一市场交易中 → 10s 自动刷新；全休市 → 0（前端停止轮询，只显示最后更新）
  - 东财 `fetch_index_batch` 补 `f15/f16/f17/f18`（高/低/今开/昨收），腾讯兜底补 `f[5]` 今开与 `f[30]` 行情时间
- **消息栏** `GET /api/news?region=cn|intl&limit=10` + `POST /api/news/refresh`
  - **国内**：东财 7x24 快讯；**国外**：Google News / CNBC / Investing / BBC / FT 五源 RSS（`fetch_foreign_news` 首次接入生产链路）
  - 归一化 `{title,url,source,region,published_at,fetched_at}`；标题去标点/空白/大小写后取 SHA256 去重，
    同事件多源按来源权重保留权威源（PRD §5.2.3）
  - 按发布时间倒序取 TOP10；落库 `news_items`（`region/title_hash/rank/fetched_at`），7 天清理
  - **读取路径永不阻塞**：`GET /api/news` 只读库，数据过期时抛后台线程补拉并返回 `is_stale=true`；
    `POST /api/news/refresh` 才同步拉取，CSRF + 1 次/分钟限流
  - 可选 5 分钟常驻线程（`SF_NEWS_SCHEDULER=1`，compose 默认开）
  - RSS 五源改**并发**抓取（原串行在单源超时下会把整栏拖到分钟级），排序改按解析后的真实时间戳
- **预测栏** `GET /api/predictions?...`
  - 服务端分页（20/50，上限 100）+ 市场/方向/置信度/仅看有缺口筛选 + 综合分/涨跌幅/现价/置信度排序
  - 排序字段走白名单映射，非法值回落默认（不把前端字符串拼进 ORDER BY）
  - 顶部概览按**全期**口径：大盘判断、综合分、方向分布、置信度分布、样本数、缺口数
  - 联 `quotes_snap` 取现价/涨跌幅/PE/PB
- **K 线抽屉 + 周期聚合**：`GET /api/stock/<m>/<c>/klines?period=day|week|month`，
  周/月由日线聚合（开=首日开、收=末日收、高/低=区间极值、量=累加），柱子标区间最后交易日
- **前端抽出可复用 `KlinePanel`**：主图（蜡烛+MA5/10/20）+ 成交量 + 指标副图（MACD | KDJ | RSI 切换），
  十字光标三图联动、周期/天数切换、复权口径标注；首页抽屉与个股页共用同一实现（原个股页 200 行图表代码下沉）

### 新增（交易日历 market_calendar：M3 回测的底座）

- **`services/holidays.py`**：A 股 / 港股法定假期表，2026、2027 两年，逐条标注国务院办公厅通知与
  香港政府宪报来源。A/HK 分表——港股有佛诞、耶稣受难节、重阳、特区成立日，A 股过圣诞港股不过、
  反之亦然，用一张表硬套必然错
- **`deploy/sync_calendar.py`**：两段拼接生成 `market_calendar`
  - 历史段：由指数日线**反推**（有 K 线即交易日），A 用上证 `000001`、HK 用恒生 `HSI`
  - 未来段：工作日 − 法定假期；年份未收录时告警并截断，不猜
  - A 股关键口径：**调休上班的周六日交易所不开市**，故交易日 = 周一至周五 − 放假日期，
    调休上班日（2026-02-14/02-28/05-09/09-20/10-10）无需特殊处理，表里仅注释保留备查
  - 自检：指数最后有行情那天必须是交易日，否则直接抛错（防止日历与真实行情错位）
  - CLI：`--markets A,HK` / `--back 640` / `--ahead 400` / `--dry-run`
  - 实测：A 1352 行（2024-04-19 ~ 2027-12-31）、HK 1335 行（2024-05-06 ~ 2027-12-31）
- `holidays_of_year()` 未收录年份返回 **`None` 而非空 dict**：区分"已收录但无假期"与"未收录"，
  后者若当空 dict 会把全年假日按开市处理
- 消费端：`calendar_verified=True`、`calendar_source=db`，「交易日历无数据，降级 weekday_fallback」告警消失；
  **未覆盖市场（US/JP/KR/SG/IN/UK/DE/FR）如实保持 `weekday_fallback`，不伪造已验证**

### 变更（数据层）

- `predictions` 新增 `gap_count` / `gaps_json`：三层数据缺口落库，"仅看有缺口"筛选与摘要提示不再依赖内存态
- `news_items` 新增 `title_hash` + **唯一索引 `uq_news_title_hash`**：消息栏同事件只留最早来源；
  pipeline 写入行该列为 NULL（MySQL 唯一索引允许多个 NULL），既有 INSERT 路径不受影响

### 变更（部署）

- 主 compose 接入独立代理容器（PRD D10）：`web` 加入 `zstock_proxy_net`，注入
  `HTTP_PROXY/HTTPS_PROXY=http://zstock-proxy:7890`，`NO_PROXY` 覆盖国内外数据源域名 ——
  代理挂掉只影响"国外"栏，国内行情/新闻仍直连
- `deploy/proxy/docker-compose.yml` 固定网络名 `zstock_proxy_net`；`install-docker.sh` 先建网络再起代理
- 修正 `install-docker.sh` 仍在调用已删除的 `migrate_sqlite_to_mysql.py`（D11 移除 SQLite 后遗留），改为按需调用 `migrate_2_0.py`
- README 移除"SQLite 兜底"表述（与实际实现矛盾）

### 修复

- **验收脚本会清空业务库（数据安全，已实测复现）**：`verify_db_rewrite.py` / `verify_p0_1_guard.py`
  开头无条件 `DELETE FROM` 业务表（无 WHERE、无库名校验）。2026-12-08 实测把 pipeline 刚写入的
  124 条预测、30529 行 K 线、54 条快讯清到只剩测试夹具（`runs` 表只剩 `20991231_235900`）。
  - 新增 `deploy/test/_guard.py::require_test_db()`：`DB_NAME` 不含 `test` 即拒绝运行并打印正确用法，
    确知可清空时用 `SF_TEST_ALLOW_PROD=1` 显式放行（放行后 5 秒倒计时可 Ctrl-C 中止）
  - 三个脚本接入守卫；验收统一用独立测试库 `zstock_test`
  - `verify_home_m1.py` 补收尾清理：原先只在开头清测试夹具，跑完会把期号 `2099...` 的假数据留在库里
- 首页 `a-spin` 首帧读 `idx.items.length` 时 `items` 尚未返回 → 渲染报错（改 `(idx.items || []).length`）
- **时区（容器部署实测暴露，影响面覆盖整条链路）**：`python:3.11-slim` 默认 UTC，
  而代码里 11 处 `datetime.now()` 是当北京时间用的，容器内整体少 8 小时。
  最严重的后果是 pipeline 的结算守卫把港股午盘误判为"未收盘"，**港股预测永远不会结算**。
  - 新增 `config.now_bj()`（`ZoneInfo("Asia/Shanghai")` + naive），`services/providers/base.now_iso()` 改用
  - 统一改造 `run_pipeline.py`(3) / `db.py`(1) / `services/news.py`(2) / `services/providers/eastmoney.py`(1) /
    `app/blueprints/system.py`(1) / `deploy/backfill_klines.py`(1) / `deploy/weekly_check.py`(1)
  - `db.get_conn()` 加 `init_command="SET time_zone = '+08:00'"`：SQL 里的 `NOW()`
    必须与 Python 侧同口径，否则"近 24 小时"窗口整体偏一天（连外部 RDS 时同样成立）
  - compose 给 `web`/`mysql` 加 `TZ: Asia/Shanghai`；`mysql-tuning.cnf` 加 `default-time-zone='+08:00'`
- **MySQL 调优配置从来没有生效过**：`mysql-tuning.cnf` 以 bind mount 挂入时权限是 0777，
  mysqld 启动直接 `[Warning] World-writable config file ... is ignored` 静默跳过。
  实测 `max_connections` 一直是默认 151、`performance_schema` 一直是 ON。
  改为 `deploy/mysql/Dockerfile` COPY 进镜像（权限 0644，Windows/Linux 行为一致）
- **pipeline 自 M0 起就跑不通（两处重构遗留断裂，已实测复现）**：
  - `services/providers/pool.build_stock_pool()` 返回结构被改成 `{pool_a, pool_hk, counts}`，
    但 `run_pipeline` 仍读 `pool["pool"]` / `pool["stats"]` → `KeyError: 'pool'`。
    返回结构改为同时提供 `pool`（合并列表）/ `stats`（台账口径）/ `pool_a`/`pool_hk`/`counts`
  - `S.INDEX_SECMAP` 随 `scrapers.py` 拆分一起消失但调用方还在用 → `AttributeError`。
    在 `services/providers/pool.py` 重建并通过 `services.providers` 导出
- **API 时间字段被序列化成 RFC 1123**：MySQL DATETIME 经 pymysql 是 `datetime` 对象，
  Flask 默认编码成 `"Tue, 08 Dec 2026 15:49:16 GMT"` —— 北京时间挂 GMT 后缀。
  `SafeJSONProvider` 增加 `default()` 统一输出 `%Y-%m-%d %H:%M:%S`（覆盖所有接口，不只消息栏）
- **本地直连登录不通（阻断性）**：compose 写死 `SF_URL_PREFIX=/forecast` →
  `SESSION_COOKIE_PATH=/forecast/`，而路由实际在 `/api/...`。生产经 nginx 剥前缀没暴露，
  但直连 `127.0.0.1:8501` 时浏览器不发送该 cookie，**所有接口 401、页面永远停在登录页**。
  改 `SF_URL_PREFIX: "${SF_URL_PREFIX-/forecast}"`（单横线，空值可覆盖默认），
  本地 `.env` 置空、`install-docker.sh` 生成的 `.env` 显式写 `/forecast`
- **技术面打分全池失效（数据源被封，已实测复现）**：腾讯 `appstock/app/fqkline/get`（个股复权日线）
  整个接口被 WAF 拦截，连 `sh600000` 都返回 501 + `waf.tencent.com` 页面。
  2026-12-08 17:42 之后三轮 pipeline 的 `tech_score` 全为 NULL、132/132 标的「数据不足」，
  `tech_avg` 从 77.8 掉到空——而单看 pipeline 退出码是 0，不看 tech_null 根本发现不了。
  - `fetch_kline_ex()` 在 `fqkline` 拿不到时降级走 `appstock/app/kline/kline`（指数与个股不复权，正常）
  - **降级必须如实标注口径**：返回 `{rows, fq}`，`fq=""` 表示不复权。`run_pipeline` / `backfill_klines`
    落库前核对 `fq == "hfq"` 才写，否则 `[跳过]` 并告警——绝不把不复权数据标成 `hfq` 污染回测底座
  - 修复后实测 `tech_avg=77.8`、`tech_null=0`，`klines` 表仍只有 `hfq` 一种口径
- **熔断被业务性失败误触发**：`base.HttpClient` 把 501 当网络故障，连续 5 个标的不支持就熔断
  `web.ifzq.gtimg.cn` 120s——132 只里 100+ 拿不到 K 线，看起来像"数据源挂了"，实际是标的级确定性响应。
  `request()` 增加分类：400/404/410/501 记 debug 后返回 `None`，不重试、不计熔断
- **`fetch_kline()` 对指数静默返回空**：`fqkline` 不支持指数，但 `pool.fetch_index_kline()` 一直在调它，
  指数趋势因子（MA20/MA60、5/20 日涨幅）长期为空且无任何报错。新增 `fetch_index_kline()`
  走 `kline/kline`，`run_pipeline` 指数一律改走该入口
- **指数缺失时大盘判断无声降级**：`analysis.forecast_market()` 原来在 `idx_rows` 为空时静默跳过趋势层。
  改为写入 risks「指数趋势数据缺失……趋势权重未生效」并 `log.warning`，报告里能看见而不是看起来正常

### 修复（数据源可用性，2026-12-08 当日实测二次排查）

- **腾讯复权 K 线换了域名才通（决定 A 股 K 线能否落库）**：WAF 拦的是
  `web.ifzq.gtimg.cn` 上的 `fqkline/get` / `hkfqkline/get` **路径**（501 + `waf.tencent.com` 页面），
  **同一接口在裸域 `ifzq.gtimg.cn` 上完全正常**，后复权数值与库内历史逐日一致
  （`sz000002` 12-07 收盘 1192.786 两边相同）。新增 `KLINE_HOSTS` 降级链
  `ifzq → web.ifzq → proxy.finance.qq.com/ifzqgtimg`，`fqkline` / `hkfqkline` / `kline` 三类路径统一走
  `_kline_get()`。改前 A 股 100% 落不了库，改后 A 股 hfq 全量落库（仅北交所如实返回不复权）
- **港股热股池永久为 0**：港股成交额榜 / 涨幅榜依赖 `push2.eastmoney.com/api/qt/clist/get`，
  而该域名被 IP 级限流时整站 `RemoteDisconnected`（A 股人气榜走 `emappdata` 不受影响，所以只有港股空）。
  实测 `push2delay.eastmoney.com` / `push2delay2` 是延时行情域名、此时仍可用。新增 `CLIST_HOSTS`
  链式降级，并在 `source_detail` 与池子 `notes` 里**如实标注「延时行情，约滞后 15 分钟」**——
  收盘后排序与实时一致，盘中不能冒充实时
- **K 线落库连续性守卫（口径污染的最后一道闸）**：`db.upsert_klines` 写入 `hfq` 前校验
  序列内最后一根与前一根的收盘比值，落在 0.5~2.0 之外一律拒写并告警。
  起因是实测发现 provider 的 `fq` 标记**不足以信任**：除权除息日盘后，腾讯 `hfqday` 的当日那根
  已用**新**复权因子、而历史几根还是**旧**因子，同一响应里自相矛盾（`sh600839` 12-08 写入 193.68、
  12-07 仍是旧因子的 249.55，比值 0.776），provider 却如实回 `fq="hfq"`。
  宁可当日缺一根，不留错的一根

### 已知限制（K 线底座技术债，需后续迭代）

- **腾讯后复权是滚动基准**：除权后全部历史值会按新因子重算。若腾讯在除权日盘后只更新当日、
  未同步重算历史，`klines` 表会出现"新值 + 旧历史"的断口。当前策略是拒写 + 靠每日 250 天窗口
  重新 upsert 自愈（腾讯结算完成后比值恢复正常即自动补齐）。根治方案是改存
  「不复权价 + 复权因子」，回测时按需复权——属 M3 回测底座改造范围，未开工
- 2026-12-08 首轮落库后统计：280 只里 47 只当日收盘与前一交易日比值异常（17%），已备份到
  `klines_bak_20261208_p0fix` / `_p0fix2` 并清理重写；重写后仍有 45 只当日缺一根
  （17 只港股本身无 hfq 数据、2 只除权日被守卫拒写、其余为降级跳过）

### 验收

- `deploy/test/verify_home_m1.py`（新增，80 项全通过）：指数栏字段完整性/区域过滤、消息时间解析与去重、
  upsert 幂等与 24h 活跃窗口、CSRF 与刷新限流、预测分页/筛选/排序/SQL 注入防护、周期聚合口径、旧接口不回归、
  API 时间字段格式（`%Y-%m-%d %H:%M:%S`，防 RFC 1123 回归）
- `deploy/test/verify_contracts.py`（新增，19 项全通过，**不需要 MySQL / 外网**）：入口脚本符号契约
  （AST 扫 `S.xxx` 等引用是否真实存在）、`build_stock_pool()` 返回结构契约、禁止裸 `datetime.now()`。
  专门盯"M0 只改了一半"这类断裂——上面两个 pipeline 遗留 bug 就是它该拦住却没拦住的那类
- `build/test/render-smoke.js`（新增，13 项全通过）：jsdom 挂载真实 bundle，校验三栏渲染、状态标签、
  消息列表、预测表格与缺口标签，确保无运行时错误
- `deploy/test/verify_calendar.py`（新增，65 项全通过）：A. 假期表完整性 + 未收录年份必须返回 `None`；
  B. 同步产物与指数日线逐日对账（不能出现"有 K 线却判休市"）；C. 24 条已知日期逐条核对
  （春节/国庆/佛诞/受难节/调休上班的周六日）；D. 状态机消费端（含次一交易日跳假期）；
  E. 未覆盖市场必须保持 `weekday_fallback`。
  前置依赖：`verify_session` / `verify_p0_1_guard` 会清日历，脚本内置 `ensure_calendar()` 自愈补数
- `deploy/test/verify_app_split.py` 路由基线 18 → 22 条（新增 4 条 M1 接口）
- M0 既有 5 个 verify 脚本全量回归通过（contracts 19 / calendar 65 / M1 80 / session / p0_1 / backfill /
  db_rewrite / p0_fixes / app_split 八个脚本全绿）
- **Docker 本地部署实测**：`zstock-web` + `zstock-mysql` 均 Up，22 表建表 0 失败，
  `run_pipeline.py` 容器内端到端 66s 跑完（124 只标的），`runs/news_items/klines/predictions` 时间戳全为北京时间


## [1.8.0] - 2026-11-11

### 新增（自动化体检 + K 线指标副图）
- **`deploy/weekly_check.py` 每周策略绩效体检**：全池回测（恒带置信度加权，可选止损）→ JSON 存档 `data/checks/pool_check_*.json` + stdout 摘要与单行健康摘要（便于 grep/监控）；无数据时退出码 1。README 附 cron 示例（每周一 08:00）
- **K 线 API 指标序列**：`/api/stock/<m>/<c>/klines?indicators=1` 逐行返回 rsi14/macd_dif/macd_dea/macd_hist/kdj_k/kdj_d/kdj_j（口径与分析层一致：Cutler RSI、RSV→SMA KDJ），预热期为 null
- **个股 K 线图升级为四面板**：K线+均线 → 成交量 → MACD（柱+DIF/DEA）→ RSI（含 70/30 虚线参考），tooltip 带 RSI/DIF/DEA 值，dataZoom 四面板联动
- `backtest.py` 抽取 `load_pool_from_db()`（CLI / Web / 体检脚本三处复用，SQL 只留一份）

## [1.7.0] - 2026-11-11

### 新增（组合加权与风控）
- **引擎止损** `stop_loss_pct`（百分数单位，0=关）：
  - 触发口径：持仓中当日 low 触及止损价即成交——跳空低开按开盘价、否则按止损价
  - **止损冷却**：止损后同一信号不再入场，信号转空后恢复（防止"止损后立刻买回"）
  - 交易明细新增 `reason` 字段（signal/stop/open），CLI 与 Web 表格展示
- **置信度加权组合** `weighted_pool_curve`：看涨标的按置信度加权（confidence_score 显式优先，缺省 高/中/低 = 3/2/1），日频调仓含换手费用（佣金双边 + 卖出印花），收盘近似口径，与 sleeve 等权组合互为参照
- CLI：`--stop-loss 8`（=8% 止损）、`--weighted`（全池附带加权组合）；Web：全池/单标的止损输入、加权组合统计卡与曲线（橙线）
- API：pool/stock 坞点支持 `stop_loss`，pool 支持 `weighted`（默认开）

### 修复
- 回测交易 `ret_pct` 口径统一为百分数（未平仓标记此前漏乘 100，与已平仓/展示不一致）
- 全池 SQL 丢失 `FROM predictions` 与误查不存在的 `confidence_score` 列（1.6.0 引入的 500）

## [1.6.0] - 2026-11-11

### 新增（Web 策略绩效页）
- **「回测与准确率」页新增策略绩效区**：
  - **全池预测跟随**：一键生成等权组合 vs 买入持有基准（ECharts 资金曲线对比 + 分方向前瞻收益表 + 分标的超额表），支持起始日过滤，结果 60s 缓存
  - **单标的策略回测**：表单选 ma/rsi/pred 策略与参数，输出绩效统计 + 资金曲线 + 交易明细
- **API**：`GET /api/backtest/pool?since=` 与 `GET /api/backtest/stock/<market>/<code>?strategy=&fast=&slow=&rsi_*&since=`，参数校验与缺数据时的明确报错（指引跑回补/pipeline）

### 修复
- 表格列格式化改用 ant-design-vue 4 的 `#bodyCell` 插槽（原 `render` 回调为旧版 API，在 antd-vue 4 下被忽略——命中率三表的颜色/百分比格式实际未生效，现修复）

## [1.5.0] - 2026-11-11

### 新增（P3：全池预测跟随回测 + 等权组合）
- **`pred_pool_report`**：对 predictions 全池批量回测，回答"跟三层预测操作到底赚不赚钱"：
  - **等权 sleeve 组合模拟**：总资金均分各标的独立跑 pred_follow（复用单标的引擎保证成交/费用口径一致），组合曲线=按日合并（停牌缺日沿用前值、标的数据前记现金）；基准=同 universe 等权买入持有
  - **分方向前瞻收益**：看涨/看跌/震荡 预测后的实际次日（预测目标日）/5日收益与胜率
  - **分标的绩效表**：策略收益 / 买入持有 / 超额 / 交易 / 胜率，按超额降序
  - CLI：`python backtest.py --pool [--since ...] [--json ...]`
- `pred_pool_report(..., min_bars)` 样本门槛参数化

### 修复
- **`pred_positions` 生效时点**：原实现预测(P)自 P+1 根 K 线起生效、P+2 开盘才成交，**丢掉预测目标日本身**；改为预测(P)更新「最后一条日期 ≤ P 的 K 线」起的持仓意图、下一根开盘成交，恰好持有预测目标日。周末/节假日预测自动回溯到前一交易日（下一交易日开盘成交），同日多次预测按时间戳后者生效

## [1.4.0] - 2026-11-10

### 新增（量化能力：指标序列化 + 策略回测器）
- **`indicators.py` 序列化 API**：`rsi_series` / `kdj_series` / `compute_series`（与 klines 等长的对齐序列，样本不足处置 None）；`kdj()` 改为委托 `kdj_series` 保证标量/序列口径零漂移，`rsi()` 标量行为不变（简单平均/Cutler 口径，与序列版逐位一致）
- **`backtest.py` 策略回测器**（纯 Python，零新增依赖，适配低配主机）：
  - 执行口径防未来函数：t 日收盘信号 → **t+1 日开盘**成交，全仓进出、只做多
  - 费用模型：佣金双边 + 卖出印花税（默认万三/万五）+ 滑点 bps
  - 绩效报告：累计/年化收益、最大回撤、夏普、胜率、盈亏比、**买入持有基准对比**、交易明细
  - 内置策略：`ma_cross`（双均线）、`rsi`（均值回归，进出场状态机）、`pred`（**三层预测跟随**——持有最近一次"看涨"预测，次日起生效，直接检验预测框架的可交易性）
  - CLI：`python backtest.py --code 600519.SH --strategy ma|rsi|pred [--fast/--slow/--since/--json ...]`

### 修复
- **`get_klines` 的 `limit` 语义**：原为"最早 N 根"（ASC LIMIT），改为"**最近** N 根、升序输出"——修复 K 线前端兜底路径在库中数据多时取到陈旧数据的问题

## [1.3.0] - 2026-11-10

### 新增（量化底座：K 线历史落库）
- **`klines` 表**：按 `code+market+date` 幂等积累日线 OHLCV（MySQL/SQLite 双 schema），口径统一**后复权（hfq）**——后复权历史值不随新增除权事件变动，避免前复权"每次除权全量重算"导致的新旧口径混杂
- **每日增量落库**：pipeline 抓 K 线时同步以后复权重取一份入 `klines`（分析路径保持前复权不变，行为零变化）；落库失败仅告警不阻断主流程
- **`deploy/backfill_klines.py` 历史回补**：以 `end` 为游标向前翻页（实测腾讯 A 股 fqkline 认 start/end 区间、港股 hkfqkline 只认 end+count，统一 end 翻页两市通用；单次上限 640 根），支持 `--since/--codes/--market/--limit/--list`，幂等可重复执行
- `db.py` 新增 `upsert_klines` / `get_klines` / `kline_coverage`（覆盖体检）
- `scrapers.py` `fetch_kline` 支持 `fq`（qfq/hfq/''）与 `start/end` 参数，默认行为不变
- `migrate_sqlite_to_mysql.py` 表清单补上 `klines`（迁移不丢历史）

## [1.2.0] - 2026-10-27

### 变更
- **部署模式改为 Docker Compose**：`zstock-web`（Flask + gunicorn）+ `zstock-mysql`（mysql:8.0），替换原 systemd + 裸机 venv
- **数据层迁移到 MySQL**：结构化数据 + 报告 HTML 全部入库，`mysqldump` 一条命令即完整备份；保留 SQLite 兜底（未设 `DB_HOST` 时本地开发可用）
- **新增 `reports` 表**：报告 HTML/JSON 全文入库，报告页优先从库读取
- **MySQL 低内存调优**：`innodb_buffer_pool_size=128M`、关 performance_schema 等，适配 2G 主机（实测 MySQL 145M + web 40M）
- cron 改为 `docker compose exec web python run_pipeline.py`
- 移除 systemd 服务文件，新增 `install-docker.sh` 一键 Docker 部署

### 新增
- `Dockerfile`（python:3.11-slim）
- `docker-compose.yml`（web + mysql，健康检查，内存限额）
- `deploy/mysql-tuning.cnf`（MySQL 调优）
- `deploy/migrate_sqlite_to_mysql.py`（SQLite → MySQL 迁移，可重复执行）
- `deploy/install-docker.sh`（一键部署 + 自动数据迁移）

### 修复
- MySQL 8 `rank` 保留字导致建表失败（加反引号）

## [1.1.0] - 2026-10-27

### 新增
- **总览 Dashboard**（`/dashboard`）：最新期大盘判断、预测方向与置信度分布、回测速览、最近运行、系统状态
- **规则与研判配置页**（`/settings`）：43 项阈值可视化可调（三层权重、方向阈值、基本面分档、估值阈值、技术面权重、大盘广度线、回测阈值），保存即生效，支持一键恢复默认
- **LLM 研判配置**：Web 页可开关、填 API Base/Key/Model、一键测试连接；OpenAI 兼容（DeepSeek / Mimo 等），未配置自动降级为规则叙事
- **规则配置持久化**：`data/rules_config.json`，`analysis.py` 每次打分读盘，Web 改配置即刻生效

### 变更
- **改为每日分析**：cron 由「周六日 22:00」改为「每日 22:00」
- **预测目标由「下周」改为「次一交易日」**，报告标题、章节、口径全部同步改写
- **消息面窗口改为当日** 00:00 至执行时点
- **回测震荡阈值**默认由 3% 收敛到 1%（每日口径）
- 三层打分阈值参数化，默认值与 1.0 行为一致

### 安全
- **凭据脱敏**：代码不再包含任何真实口令/密钥
  - `SF_ADMIN_PASSWORD` 必填，缺失拒绝启动（避免用已知口令上线）
  - `SF_SECRET_KEY` 缺省时自动生成并持久化到 `data/secret_key.txt`
  - systemd 改用 `EnvironmentFile=/etc/stock-forecast.env`（权限 600，不入库）
  - `install.sh` 首次安装自动生成随机口令并打印

## [1.0.0] - 2026-10-19

### 新增
- **热股池抓取**：A股东财人气榜 TOP100 ∪ 同花顺热股榜 TOP100；港股东财成交额榜 TOP100 ∪ 涨幅榜 TOP50（热度代理口径），按代码去重合并、标注来源与抓取时间
- **三层分析框架**：基本面（值不值得买）→ 估值（贵不贵）→ 技术面（相对时机）逐层打分，交叉验证输出方向、置信度、依据
- **大盘趋势预测**：指数趋势（MA20/60、5/20 日涨幅）+ 市场广度（涨跌家数）+ 消息面情绪 → 偏多/震荡/偏空，附影响因素与风险提示
- **消息面情绪**：东财 7x24 快讯，关键词规则打分（透明可复核）
- **HTML 报告**：无 JS、内联样式、涨红跌绿；含大盘预测、个股预测表、数据来源与抓取时间、数据缺口、固定免责声明
- **回测对账**：预测结果落库，下次运行自动回填实际涨跌与命中率（按方向/置信度/市场统计）
- **Web 平台**：报告中心、个股工作台（三层评分卡 + 历史对账）、回测与准确率
- **登录鉴权**：PBKDF2 口令哈希、服务端签名会话（HttpOnly + SameSite=Lax）、登录 CSRF、失败 5 次锁定 15 分钟、安全响应头、路径穿越防护
- **部署**：systemd（gunicorn）+ nginx 子路径反代 + crontab 定时任务 + 一键部署脚本

### 数据源（均实测）
- 东方财富人气榜 / F10 财务 / 7x24 快讯 / 指数广度
- 同花顺热股榜
- 腾讯财经批量行情与前复权日线
