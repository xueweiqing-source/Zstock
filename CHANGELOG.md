# 变更日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/) 思路记录变更。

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
