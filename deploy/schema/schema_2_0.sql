-- ============================================================================
-- Zstock 2.0 数据库 Schema（单一源，仅 MySQL）
-- ============================================================================
-- 用途：这是 Zstock 数据库结构的**唯一**定义来源。db.py 的 init_db() 读本文件，
--       deploy/migrate_2_0.py 也读本文件做幂等升级。**不要再在 Python 里内嵌 DDL。**
--
-- 执行方式（由 migrate_2_0.py 解析，勿直接 mysql < 执行）：
--   -- @section: tables         直接执行（全部 CREATE TABLE IF NOT EXISTS，天然幂等）
--   -- @section: alter_columns  先查 information_schema.COLUMNS，列不存在才执行
--   -- @section: indexes        先查 information_schema.STATISTICS，索引不存在才执行
--
-- 为什么分 section：MySQL 8.0 **不支持** `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`，
--   也不支持 `CREATE INDEX IF NOT EXISTS`（那是 MariaDB 语法），直接执行会报错，
--   所以这两类语句必须由脚本先探测再决定是否执行。
--
-- 类型约定：
--   1. 现有 7 张表（1.x 遗留）的时间字段保持 VARCHAR(32)，存 "%Y-%m-%d %H:%M:%S"。
--      原因：1.x 的写入代码直接塞字符串，改类型会破坏现有写入逻辑与既有数据。
--   2. 2.0 新增表统一用 DATETIME / DATE，便于范围查询与索引。
--   3. 迁移只做"加列/加表/加索引"，**不删列、不改类型**，保证 1.x → 2.0 可平滑升级。
--
-- 字符集：utf8mb4 / utf8mb4_unicode_ci，与 docker-compose.yml 的 mysql 服务一致。
-- ============================================================================


-- @section: tables

-- ---------------------------------------------------------------------------
-- 一、1.x 现有 7 张表（含 2.0 新增列，全新库一次建齐）
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS runs (
    run_id          VARCHAR(32)  NOT NULL PRIMARY KEY,
    generated_at    VARCHAR(32),
    weekday         VARCHAR(16),
    news_window     VARCHAR(255),
    market_trend    VARCHAR(16),
    market_score    DOUBLE,
    market_factors  TEXT,
    market_risks    TEXT,
    sentiment_score DOUBLE,
    sentiment_label VARCHAR(32),
    news_count      INT,
    stock_count     INT,
    notes           TEXT,
    -- 2.0 新增：P0-1 交易日守卫
    is_trading_day  TINYINT(1)   DEFAULT NULL COMMENT '本期是否为交易日；周末/节假日跑出的预测置 0',
    skipped_reason  VARCHAR(255) DEFAULT NULL COMMENT '非交易日跳过原因，如 "周末" / "节假日: 国庆"',
    -- 2.0 新增：§9.1 引擎来源标注（原先 engine 只活在报告 HTML 里，首页无从取值）
    engine          VARCHAR(64)  DEFAULT NULL COMMENT '本期大盘研判引擎：rule / llm:<model>；NULL=历史期未记录或非交易日未研判',
    llm_used        TINYINT(1)   DEFAULT NULL COMMENT '本期是否真的采用了 LLM 结论；NULL=未记录/未研判，不等于 0',
    engine_note     VARCHAR(255) DEFAULT NULL COMMENT '降级原因如实记录：未配置 / 调用失败 / 输出不合规 / 非交易日未研判',
    KEY idx_runs_time (generated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS reports (
    run_id      VARCHAR(32) NOT NULL PRIMARY KEY,
    html        LONGTEXT,
    json_data   LONGTEXT,
    created_at  VARCHAR(32),
    CONSTRAINT fk_reports_run FOREIGN KEY (run_id) REFERENCES runs(run_id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS pool_items (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    run_id          VARCHAR(32),
    code            VARCHAR(16),
    market          VARCHAR(8),
    name            VARCHAR(64),
    `rank`          INT,
    sources         TEXT,
    sources_detail  TEXT,
    tags            TEXT,
    fetched_at      VARCHAR(32),
    UNIQUE KEY uq_pool (run_id, code, market),
    KEY idx_pool_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS predictions (
    id              INT AUTO_INCREMENT PRIMARY KEY,
    run_id          VARCHAR(32),
    code            VARCHAR(16),
    market          VARCHAR(8),
    name            VARCHAR(64),
    direction       VARCHAR(16),
    confidence      VARCHAR(8),
    composite_score DOUBLE,
    brief           TEXT,
    fund_score      DOUBLE, fund_verdict VARCHAR(32), fund_dir VARCHAR(16),
    val_score       DOUBLE, val_verdict  VARCHAR(32), val_dir  VARCHAR(16),
    tech_score      DOUBLE, tech_verdict VARCHAR(32), tech_dir VARCHAR(16),
    price_at_pred   DOUBLE,
    created_at      VARCHAR(32),
    result_pct      DOUBLE,
    hit             INT,
    result_date     VARCHAR(32),
    -- 2.0 新增
    target_date     DATE         DEFAULT NULL COMMENT 'P0-1：预测目标交易日（t+1）。回测按此列对账，不再用实时价',
    confidence_score DOUBLE       DEFAULT NULL COMMENT 'P0-3：数值化置信度 0-100，原先算了未落库',
    run_type        VARCHAR(16)  DEFAULT 'scheduled' COMMENT 'scheduled=定时正式跑 / manual=手动补跑 / backfill=历史回填',
    gap_count       INT          DEFAULT 0 COMMENT '三层数据缺口条数（预测栏「仅看有缺口」筛选依据）',
    gaps_json       TEXT         DEFAULT NULL COMMENT '缺口明细 JSON 数组，如 ["基本面-PB","技术面-RSI14"]',
    UNIQUE KEY uq_pred (run_id, code, market),
    KEY idx_pred_code (code, market),
    KEY idx_pred_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quotes_snap (
    run_id      VARCHAR(32),
    code        VARCHAR(16),
    market      VARCHAR(8),
    price       DOUBLE,
    change_pct  DOUBLE,
    pe_ttm      DOUBLE,
    pb          DOUBLE,
    ma20        DOUBLE,
    ma60        DOUBLE,
    rsi14       DOUBLE,
    macd_hist   DOUBLE,
    pos_52w     DOUBLE,
    chg_5d      DOUBLE,
    PRIMARY KEY (run_id, code, market)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS news_items (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    run_id      VARCHAR(32),
    news_time   VARCHAR(32),
    title       VARCHAR(512),
    summary     TEXT,
    url         VARCHAR(512),
    source      VARCHAR(64),
    -- 2.0 新增：首页消息栏需要国内外分栏 + TOP10 + 去重
    region      VARCHAR(16)  DEFAULT 'domestic' COMMENT 'domestic=国内 / foreign=国外（消息栏 TAB 分栏依据）',
    hash        CHAR(64)     DEFAULT NULL COMMENT '标题+链接的 SHA256，用于跨期去重',
    title_hash  CHAR(64)     DEFAULT NULL COMMENT '标题归一化（去标点/大小写/空白）后的 SHA256，同事件多源去重依据',
    `rank`      INT          DEFAULT NULL COMMENT '当期 TOP10 排序名次，1-10；未进榜为 NULL',
    fetched_at  DATETIME     DEFAULT NULL COMMENT '本条实际抓取时间（消息栏每 5min 拉取）',
    -- 消息栏同事件去重：title_hash 唯一。1.x/ pipeline 写入的行该列为 NULL，
    -- MySQL 唯一索引允许多个 NULL，因此不影响既有 INSERT 路径。
    UNIQUE KEY uq_news_title_hash (title_hash),
    KEY idx_news_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS klines (
    code        VARCHAR(16)  NOT NULL,
    market      VARCHAR(8)   NOT NULL,
    `date`      VARCHAR(16)  NOT NULL,
    open        DOUBLE,
    high        DOUBLE,
    low         DOUBLE,
    close       DOUBLE,
    volume      DOUBLE,
    fq_type     VARCHAR(8)   NOT NULL DEFAULT 'hfq',
    updated_at  VARCHAR(32),
    PRIMARY KEY (code, market, `date`),
    KEY idx_klines_date (`date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 二、2.0 新增：股票池与自选（PRD §6 / §10.1）
-- ---------------------------------------------------------------------------

-- 全量个股主数据：股票池默认展示热点股 + 实时搜索走本地库（避免每次打外网）
CREATE TABLE IF NOT EXISTS stock_master (
    code        VARCHAR(16)  NOT NULL,
    market      VARCHAR(8)   NOT NULL COMMENT 'SH / SZ / BJ / HK / US / KR',
    name        VARCHAR(64)  NOT NULL,
    name_pinyin VARCHAR(32)  DEFAULT NULL COMMENT '名称拼音首字母大写，如 贵州茅台 -> GZMT',
    name_en     VARCHAR(128) DEFAULT NULL COMMENT '英文名（东财列表只给中文名，取不到即 NULL）',
    currency    VARCHAR(8)   DEFAULT 'CNY',
    industry    VARCHAR(64)  DEFAULT NULL,
    lot_size    INT          DEFAULT NULL COMMENT '每手股数，无可靠源时为 NULL 不猜',
    list_date   DATE         DEFAULT NULL,
    delist_date DATE         DEFAULT NULL,
    is_st       TINYINT(1)   NOT NULL DEFAULT 0 COMMENT 'ST / *ST / 退市整理：名称含 ST 即置 1',
    status      VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT 'active / suspended / delisted',
    is_hot      TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '股票池默认展示的热点股标记',
    hot_rank    INT          DEFAULT NULL COMMENT '热点榜名次，越小越热',
    hot_source  VARCHAR(64)  DEFAULT NULL COMMENT '热度来源，如 人气榜 / 成交额榜（热度代理）',
    synced_at   DATETIME     DEFAULT NULL COMMENT '本条最近一次随全量同步写入的时间',
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (code, market),
    KEY idx_sm_hot (is_hot, hot_rank),
    KEY idx_sm_name (name),
    KEY idx_sm_pinyin (name_pinyin),
    KEY idx_sm_market (market, status, is_hot, hot_rank),
    KEY idx_sm_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 自选分组（D8：自选可属多个分组，故分组独立成表）
CREATE TABLE IF NOT EXISTS watch_groups (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(64)  NOT NULL,
    sort_order  INT          NOT NULL DEFAULT 0,
    is_default  TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '默认组：不可删；自选移出全部分组时自动回落此组',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_wg_name (name),
    KEY idx_wg_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 自选个股本体（**不含 group_id**，分组关系在 watchlist_groups）
CREATE TABLE IF NOT EXISTS watchlist (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    code        VARCHAR(16)  NOT NULL,
    market      VARCHAR(8)   NOT NULL,
    name        VARCHAR(64)  DEFAULT NULL,
    note        VARCHAR(255) DEFAULT NULL,
    sort_order  INT          NOT NULL DEFAULT 0,
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_wl_code (code, market),
    KEY idx_wl_sort (sort_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 自选 × 分组 多对多关联（D8 核心）
-- 删除分组只解除关联（group_id 级联删），不删 watchlist 本体（watch_id 级联仅在删自选时生效）
CREATE TABLE IF NOT EXISTS watchlist_groups (
    watch_id    INT NOT NULL,
    group_id    INT NOT NULL,
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (watch_id, group_id),
    KEY idx_wlg_group (group_id),
    CONSTRAINT fk_wlg_watch FOREIGN KEY (watch_id) REFERENCES watchlist(id) ON DELETE CASCADE,
    CONSTRAINT fk_wlg_group FOREIGN KEY (group_id) REFERENCES watch_groups(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 三、2.0 新增：首页指数栏（PRD §5）
-- ---------------------------------------------------------------------------

-- 指数快照：每个交易日每个指数一条，供休市展示与历史回看
CREATE TABLE IF NOT EXISTS index_quotes (
    market      VARCHAR(8)   NOT NULL,
    code        VARCHAR(16)  NOT NULL,
    `date`      DATE         NOT NULL,
    name        VARCHAR(64)  DEFAULT NULL,
    price       DOUBLE       DEFAULT NULL COMMENT '现价 / 休市时为最近交易日收盘价',
    change_amt  DOUBLE       DEFAULT NULL,
    change_pct  DOUBLE       DEFAULT NULL,
    `open`      DOUBLE       DEFAULT NULL COMMENT '今开 / 休市时为最近交易日开盘价',
    prev_close  DOUBLE       DEFAULT NULL COMMENT '昨收',
    amount      DOUBLE       DEFAULT NULL COMMENT '成交额（可选）',
    status      VARCHAR(16)  DEFAULT NULL COMMENT 'trading=交易中 / closed=已收盘 / holiday=休市',
    quote_time  DATETIME     DEFAULT NULL COMMENT '数据时点（市场本地时间）',
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (market, code, `date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 指数日线：用于"前 1 交易日开/收"，也用于指数 K 线
CREATE TABLE IF NOT EXISTS index_daily (
    code        VARCHAR(16) NOT NULL,
    market      VARCHAR(8)  NOT NULL,
    `date`      DATE        NOT NULL,
    `open`      DOUBLE,
    high        DOUBLE,
    low         DOUBLE,
    close       DOUBLE,
    volume      DOUBLE,
    amount      DOUBLE,
    PRIMARY KEY (code, market, `date`),
    KEY idx_id_date (`date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 交易日历：市场交易时段状态机的数据依据（判断"当前 or 前 1 交易日"）
CREATE TABLE IF NOT EXISTS market_calendar (
    market         VARCHAR(8)  NOT NULL,
    `date`         DATE        NOT NULL,
    is_trading_day TINYINT(1)  NOT NULL DEFAULT 1,
    note           VARCHAR(64) DEFAULT NULL COMMENT '如 "国庆" / "春节" / "台风休市"',
    updated_at     DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (market, `date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 四、2.0 新增：回测持久化与横向对比（PRD §8.2.3 / §8.2.4）
-- ---------------------------------------------------------------------------

-- 指标/规则参数版本：回测必须绑定版本快照，保证结果可复现（PRD §8.1.3）
CREATE TABLE IF NOT EXISTS indicator_versions (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    kind        VARCHAR(32)  NOT NULL COMMENT 'technical=技术指标参数 / rule=43 项分析规则阈值',
    version     VARCHAR(32)  NOT NULL,
    params_json LONGTEXT     NOT NULL COMMENT '该版本的完整参数快照 JSON',
    is_active   TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '同 kind 下仅一条为 1（当前生效）',
    note        VARCHAR(255) DEFAULT NULL,
    created_by  VARCHAR(64)  DEFAULT NULL COMMENT '修改人（登录用户名）；系统播种/迁移为 system',
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_iv (kind, version),
    KEY idx_iv_active (kind, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 回测任务主表
CREATE TABLE IF NOT EXISTS bt_runs (
    id                   INT AUTO_INCREMENT PRIMARY KEY,
    name                 VARCHAR(128) NOT NULL,
    type                 VARCHAR(32)  NOT NULL COMMENT 'single=单标的 / pool=全池 / portfolio=组合',
    strategy             VARCHAR(64)  DEFAULT NULL,
    params_json          LONGTEXT     DEFAULT NULL COMMENT '策略参数 JSON',
    universe_json        LONGTEXT     DEFAULT NULL COMMENT '标的池 JSON',
    indicator_version_id INT          DEFAULT NULL COMMENT '绑定的指标参数版本快照（可复现关键）',
    start_date           DATE         DEFAULT NULL,
    end_date             DATE         DEFAULT NULL,
    init_cash            DOUBLE       DEFAULT NULL,
    commission           DOUBLE       DEFAULT NULL,
    stamp_tax            DOUBLE       DEFAULT NULL,
    slippage_bps         DOUBLE       DEFAULT NULL,
    stop_loss_pct        DOUBLE       DEFAULT NULL,
    status               VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT 'pending / running / succeeded / failed',
    progress             DOUBLE       NOT NULL DEFAULT 0 COMMENT '0-100',
    error                TEXT         DEFAULT NULL,
    created_at           DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at           DATETIME     DEFAULT NULL,
    finished_at          DATETIME     DEFAULT NULL,
    duration_sec         DOUBLE       DEFAULT NULL,
    KEY idx_btr_status (status, created_at),
    KEY idx_btr_type (type),
    CONSTRAINT fk_btr_iv FOREIGN KEY (indicator_version_id) REFERENCES indicator_versions(id)
        ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 回测绩效指标（横向对比的指标表数据源）
CREATE TABLE IF NOT EXISTS bt_metrics (
    run_id           INT NOT NULL PRIMARY KEY,
    total_return_pct DOUBLE DEFAULT NULL,
    ann_return_pct   DOUBLE DEFAULT NULL,
    max_drawdown_pct DOUBLE DEFAULT NULL,
    sharpe           DOUBLE DEFAULT NULL,
    calmar           DOUBLE DEFAULT NULL,
    buy_hold_pct     DOUBLE DEFAULT NULL,
    excess_pct       DOUBLE DEFAULT NULL,
    n_trades         INT    DEFAULT NULL,
    n_open           INT    DEFAULT NULL,
    win_rate_pct     DOUBLE DEFAULT NULL,
    profit_factor    DOUBLE DEFAULT NULL COMMENT 'P0-4：无盈亏比时必须写 NULL，禁止写入 inf/nan（会产出非法 JSON Infinity）',
    avg_win_pct      DOUBLE DEFAULT NULL,
    avg_loss_pct     DOUBLE DEFAULT NULL,
    CONSTRAINT fk_btm_run FOREIGN KEY (run_id) REFERENCES bt_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 净值曲线（组合曲线 + 基准曲线，供对比视图叠加）
CREATE TABLE IF NOT EXISTS bt_equity (
    run_id       INT    NOT NULL,
    `date`       DATE   NOT NULL,
    equity       DOUBLE NOT NULL,
    bench_equity DOUBLE DEFAULT NULL,
    PRIMARY KEY (run_id, `date`),
    CONSTRAINT fk_bte_run FOREIGN KEY (run_id) REFERENCES bt_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 交易明细
CREATE TABLE IF NOT EXISTS bt_trades (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    run_id      INT          NOT NULL,
    seq         INT          NOT NULL COMMENT '回测内序号',
    code        VARCHAR(16)  DEFAULT NULL,
    market      VARCHAR(8)   DEFAULT NULL,
    entry_date  DATE         DEFAULT NULL,
    entry_price DOUBLE       DEFAULT NULL,
    exit_date   DATE         DEFAULT NULL,
    exit_price  DOUBLE       DEFAULT NULL,
    shares      DOUBLE       DEFAULT NULL,
    ret_pct     DOUBLE       DEFAULT NULL,
    reason      VARCHAR(64)  DEFAULT NULL COMMENT '开平仓原因，如 "信号" / "止损" / "到期"',
    UNIQUE KEY uq_btt (run_id, seq),
    KEY idx_btt_code (run_id, code, market),
    CONSTRAINT fk_btt_run FOREIGN KEY (run_id) REFERENCES bt_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 全池模式分标的明细
CREATE TABLE IF NOT EXISTS bt_per_stock (
    run_id          INT         NOT NULL,
    code            VARCHAR(16) NOT NULL,
    market          VARCHAR(8)  NOT NULL,
    bars            INT         DEFAULT NULL,
    n_preds         INT         DEFAULT NULL,
    n_signals       INT         DEFAULT NULL,
    n_bull          INT         DEFAULT NULL,
    pred_return_pct DOUBLE      DEFAULT NULL,
    buy_hold_pct    DOUBLE      DEFAULT NULL,
    excess_pct      DOUBLE      DEFAULT NULL,
    max_dd_pct      DOUBLE      DEFAULT NULL,
    n_trades        INT         DEFAULT NULL,
    win_rate        DOUBLE      DEFAULT NULL,
    PRIMARY KEY (run_id, code, market),
    CONSTRAINT fk_btps_run FOREIGN KEY (run_id) REFERENCES bt_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 横向对比组（保存 2-5 组回测组合，便于复看）
CREATE TABLE IF NOT EXISTS bt_compare_groups (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    name         VARCHAR(128) NOT NULL,
    run_ids_json TEXT         NOT NULL COMMENT '回测 id 数组 JSON，如 [3,7,12]',
    note         VARCHAR(255) DEFAULT NULL,
    created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_btcg_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 五、2.0 新增：运维支撑
-- ---------------------------------------------------------------------------

-- 定时/异步任务执行记录（pipeline / 回测 worker / 消息栏抓取）
CREATE TABLE IF NOT EXISTS task_logs (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    task_name    VARCHAR(64) NOT NULL,
    status       VARCHAR(16) NOT NULL COMMENT 'running / succeeded / failed / skipped',
    started_at   DATETIME    DEFAULT NULL,
    finished_at  DATETIME    DEFAULT NULL,
    duration_sec DOUBLE      DEFAULT NULL,
    message      TEXT        DEFAULT NULL,
    payload_json LONGTEXT    DEFAULT NULL,
    KEY idx_tl_name (task_name, started_at),
    KEY idx_tl_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- LLM 调用记录（PRD §9.1 调用统计：最近调用时间 / 成功率 / 平均耗时）
-- ---------------------------------------------------------------------------
-- 为什么不复用 task_logs：那里的 status 是任务级四态、粒度是"一次流水线跑"，
-- 一期流水线里可能有 1 次大盘研判 + N 次连通性测试，混在一起算成功率会把
-- "测试连通"和"真实研判"搅成一个口径。这里一行 = 一次真实 HTTP 调用。
-- ok=1 只代表 HTTP 拿到内容，是否被采用另由 used 表示（模型输出不合规也算失败降级）。
CREATE TABLE IF NOT EXISTS llm_calls (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    kind         VARCHAR(32)  NOT NULL COMMENT 'market_narrative=大盘研判 / stock_narratives=个股观点 / connectivity_test=连通性测试',
    model        VARCHAR(64)  DEFAULT NULL COMMENT '本次请求的模型名（配置值，非服务端回显）',
    ok           TINYINT(1)   NOT NULL DEFAULT 0 COMMENT 'HTTP 调用是否成功拿到内容',
    used         TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '结果是否被业务采用（输出不合规时为 0）',
    duration_sec DOUBLE       DEFAULT NULL COMMENT '实测耗时（秒），含网络往返',
    http_status  INT          DEFAULT NULL COMMENT 'HTTP 状态码；连接异常时为 NULL',
    error        VARCHAR(500) DEFAULT NULL COMMENT '失败原因摘要（截断，不含密钥）',
    created_at   DATETIME     DEFAULT NULL COMMENT '调用发起时间',
    KEY idx_lc_kind_time (kind, created_at),
    KEY idx_lc_time (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 六、登录账号（2.0：口令从环境变量改为数据库持久化）
-- ---------------------------------------------------------------------------
-- 为什么落库：口令只在环境变量里时，改密码要改 .env + 重启容器，而且
-- web / worker / cron 三个入口各读一次，改一处漏一处就出现"密码到底哪个生效"。
-- 落库后**库是唯一权威**，环境变量只在首次建库时用于播种（见 db.ensure_admin_user）。

CREATE TABLE IF NOT EXISTS users (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    username      VARCHAR(64)  NOT NULL,
    password_hash VARCHAR(255) NOT NULL COMMENT 'werkzeug pbkdf2:sha256 格式，含 salt',
    is_active     TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '0=禁用（保留账号但不允许登录）',
    must_change   TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '1=首次用环境变量播种，提示改密',
    note          VARCHAR(128) DEFAULT NULL,
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    last_login_at DATETIME     DEFAULT NULL,
    UNIQUE KEY uq_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- ---------------------------------------------------------------------------
-- 烟蒂股每日筛选（docs/需求-烟蒂股每日筛选.md）
-- ---------------------------------------------------------------------------

-- 分红历史缓存：港股无批量分红接口，必须本地缓存（冷启动回填 + 每日增量）
-- year 口径：A 股 = 除权除息日所在自然年；港股 = ASSIGN_PERIOD 财报年度
CREATE TABLE IF NOT EXISTS dividend_history (
    code        VARCHAR(16)   NOT NULL,
    market      VARCHAR(8)    NOT NULL,
    ex_date     DATE          NOT NULL DEFAULT '1970-01-01',
    year        SMALLINT      NOT NULL,
    year_basis  VARCHAR(16)   NOT NULL DEFAULT 'ex_date' COMMENT 'ex_date / assign_period',
    dps         DECIMAL(18,6) DEFAULT NULL COMMENT '每股现金分红（本币）',
    dps_hkd     DECIMAL(18,6) DEFAULT NULL COMMENT '港股港元口径',
    currency    VARCHAR(8)    DEFAULT NULL,
    plan_text   VARCHAR(255)  DEFAULT NULL,
    progress    VARCHAR(32)   DEFAULT NULL,
    source      VARCHAR(32)   DEFAULT NULL,
    fetched_at  DATETIME      DEFAULT NULL,
    PRIMARY KEY (code, market, year, ex_date),
    KEY idx_dh_year (market, year)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 每期筛选运行记录（trade_date = 定价基准日，22:30 收盘后运行即当日）
CREATE TABLE IF NOT EXISTS value_screen_runs (
    run_id       VARCHAR(32)  NOT NULL,
    trade_date   DATE         NOT NULL,
    markets      VARCHAR(32)  DEFAULT NULL,
    params_json  TEXT         DEFAULT NULL COMMENT '本次生效阈值/权重',
    stage_json   TEXT         DEFAULT NULL COMMENT '各阶段进入/淘汰数与耗时',
    status       VARCHAR(16)  DEFAULT NULL COMMENT 'running/succeeded/failed/skipped',
    started_at   DATETIME     DEFAULT NULL,
    finished_at  DATETIME     DEFAULT NULL,
    error        TEXT         DEFAULT NULL,
    PRIMARY KEY (run_id),
    KEY idx_vsr_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 榜单明细：全部达标股入库，不截断；rank_no 仅用于排序展示
CREATE TABLE IF NOT EXISTS value_screen_items (
    run_id           VARCHAR(32)   NOT NULL,
    trade_date       DATE          NOT NULL,
    market           VARCHAR(8)    NOT NULL,
    code             VARCHAR(16)   NOT NULL,
    name             VARCHAR(64)   DEFAULT NULL,
    industry         VARCHAR(64)   DEFAULT NULL,
    group_kind       VARCHAR(16)   DEFAULT 'normal' COMMENT 'normal / financial',
    base_close       DECIMAL(18,4) DEFAULT NULL COMMENT '定价基准：当日收盘价',
    turnover         DECIMAL(20,2) DEFAULT NULL COMMENT '当日成交额',
    mcap             DECIMAL(20,2) DEFAULT NULL,
    dps_ttm          DECIMAL(18,6) DEFAULT NULL,
    yield_pct        DECIMAL(8,3)  DEFAULT NULL,
    div_years        SMALLINT      DEFAULT NULL COMMENT '连续分红年数',
    div_year_basis   VARCHAR(16)   DEFAULT NULL,
    gross_margin_pct DECIMAL(8,3)  DEFAULT NULL COMMENT '金融分组为 NULL',
    roe_pct          DECIMAL(8,3)  DEFAULT NULL COMMENT '金融分组判定用',
    net_margin_pct   DECIMAL(8,3)  DEFAULT NULL,
    gm_rank_pct      DECIMAL(8,3)  DEFAULT NULL COMMENT '毛利率或 ROE 的组内分位',
    nm_rank_pct      DECIMAL(8,3)  DEFAULT NULL,
    score            DECIMAL(8,3)  DEFAULT NULL,
    rank_no          INT           DEFAULT NULL,
    note             VARCHAR(500)  DEFAULT NULL COMMENT '降级/缺口/口径说明',
    PRIMARY KEY (run_id, market, code),
    KEY idx_vsi_rank (trade_date, market, group_kind, rank_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- @section: alter_columns


-- ---------------------------------------------------------------------------
-- 1.x → 2.0 增量列（库已存在时 CREATE TABLE IF NOT EXISTS 不会加列，故在此声明）
-- 由 migrate_2_0.py 先查 information_schema.COLUMNS，不存在才执行。
-- ---------------------------------------------------------------------------

ALTER TABLE runs ADD COLUMN is_trading_day TINYINT(1) DEFAULT NULL
    COMMENT '本期是否为交易日；周末/节假日跑出的预测置 0';
ALTER TABLE runs ADD COLUMN skipped_reason VARCHAR(255) DEFAULT NULL
    COMMENT '非交易日跳过原因，如 "周末" / "节假日: 国庆"';
-- §9.1 引擎来源：历史期一律留 NULL（未记录），**不回填猜测**
ALTER TABLE runs ADD COLUMN engine VARCHAR(64) DEFAULT NULL
    COMMENT '本期大盘研判引擎：rule / llm:<model>；NULL=历史期未记录或非交易日未研判';
ALTER TABLE runs ADD COLUMN llm_used TINYINT(1) DEFAULT NULL
    COMMENT '本期是否真的采用了 LLM 结论；NULL=未记录/未研判，不等于 0';
ALTER TABLE runs ADD COLUMN engine_note VARCHAR(255) DEFAULT NULL
    COMMENT '降级原因如实记录：未配置 / 调用失败 / 输出不合规 / 非交易日未研判';

ALTER TABLE predictions ADD COLUMN target_date DATE DEFAULT NULL
    COMMENT 'P0-1：预测目标交易日（t+1）。回测按此列对账，不再用实时价';
ALTER TABLE predictions ADD COLUMN confidence_score DOUBLE DEFAULT NULL
    COMMENT 'P0-3：数值化置信度 0-100，原先算了未落库';
ALTER TABLE predictions ADD COLUMN run_type VARCHAR(16) DEFAULT 'scheduled'
    COMMENT 'scheduled=定时正式跑 / manual=手动补跑 / backfill=历史回填';
ALTER TABLE predictions ADD COLUMN gap_count INT DEFAULT 0
    COMMENT '三层数据缺口条数（预测栏「仅看有缺口」筛选依据）';
ALTER TABLE predictions ADD COLUMN gaps_json TEXT DEFAULT NULL
    COMMENT '缺口明细 JSON 数组，如 ["基本面-PB","技术面-RSI14"]';

ALTER TABLE news_items ADD COLUMN region VARCHAR(16) DEFAULT 'domestic'
    COMMENT 'domestic=国内 / foreign=国外（消息栏 TAB 分栏依据）';
ALTER TABLE news_items ADD COLUMN hash CHAR(64) DEFAULT NULL
    COMMENT '标题+链接的 SHA256，用于跨期去重';
ALTER TABLE news_items ADD COLUMN title_hash CHAR(64) DEFAULT NULL
    COMMENT '标题归一化后的 SHA256，同事件多源去重依据';
ALTER TABLE news_items ADD COLUMN `rank` INT DEFAULT NULL
    COMMENT '当期 TOP10 排序名次，1-10；未进榜为 NULL';
ALTER TABLE news_items ADD COLUMN fetched_at DATETIME DEFAULT NULL
    COMMENT '本条实际抓取时间（消息栏每 5min 拉取）';

ALTER TABLE stock_master ADD COLUMN name_pinyin VARCHAR(32) DEFAULT NULL
    COMMENT '名称拼音首字母大写，如 贵州茅台 -> GZMT（股票池拼音搜索依据）';
ALTER TABLE stock_master ADD COLUMN name_en VARCHAR(128) DEFAULT NULL
    COMMENT '英文名（东财列表只给中文名，取不到即 NULL，不臆造）';
ALTER TABLE stock_master ADD COLUMN lot_size INT DEFAULT NULL
    COMMENT '每手股数，无可靠源时为 NULL 不猜';
ALTER TABLE stock_master ADD COLUMN is_st TINYINT(1) NOT NULL DEFAULT 0
    COMMENT 'ST / *ST / 退市整理：名称含 ST 即置 1';
ALTER TABLE stock_master ADD COLUMN hot_source VARCHAR(64) DEFAULT NULL
    COMMENT '热度来源，如 人气榜 / 成交额榜（热度代理）';
ALTER TABLE stock_master ADD COLUMN synced_at DATETIME DEFAULT NULL
    COMMENT '本条最近一次随全量同步写入的时间';

ALTER TABLE bt_per_stock ADD COLUMN n_signals INT DEFAULT NULL
    COMMENT '可成交信号数：生效 bar 后仍有后续交易日、真能成交的预测条数（n_preds 含落在最后一根 K 线上无法成交的信号）';

-- 指标版本管理（PRD §8.1.2）：版本需记录修改人；既有库由探测逻辑补列
ALTER TABLE indicator_versions ADD COLUMN created_by VARCHAR(64) DEFAULT NULL
    COMMENT '修改人（登录用户名）；系统播种/迁移为 system';

-- 回测绑定快照（PRD §8.1.3）：创建时冻结 technical+rule 两组参数与来源版本号，
-- 之后任何参数修改/版本回滚都不影响历史回测复现
ALTER TABLE bt_runs ADD COLUMN indicator_snapshot_json LONGTEXT DEFAULT NULL
    COMMENT '创建时冻结的指标参数快照 JSON：{technical:{...}, rule:{...}, versions:{technical:{id,version}, rule:{id,version}}}';


-- @section: indexes

-- ---------------------------------------------------------------------------
-- 2.0 新增索引（MySQL 不支持 CREATE INDEX IF NOT EXISTS，由脚本探测后执行）
-- ---------------------------------------------------------------------------

CREATE INDEX idx_runs_trading ON runs (is_trading_day);
CREATE INDEX idx_pred_target ON predictions (target_date);
CREATE INDEX idx_pred_run_type ON predictions (run_type);
CREATE INDEX idx_pred_target_code ON predictions (target_date, code, market);
CREATE INDEX idx_news_region ON news_items (region, news_time);
CREATE INDEX idx_news_hash ON news_items (hash);
-- 消息栏去重主键：同 title_hash 只留最早一条（pipeline 行 title_hash 为 NULL，不受影响）
CREATE UNIQUE INDEX uq_news_title_hash ON news_items (title_hash);
CREATE INDEX idx_news_rank ON news_items (run_id, region, `rank`);
-- 股票池：拼音首字母前缀搜索 + 按市场取热点/状态
CREATE INDEX idx_sm_pinyin ON stock_master (name_pinyin);
CREATE INDEX idx_sm_market ON stock_master (market, status, is_hot, hot_rank);
