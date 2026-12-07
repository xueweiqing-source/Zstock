-- ============================================================================
-- Zstock 1.x schema 历史快照（7 张表，不含 2.0 新增列）
-- ============================================================================
-- 用途：仅供 `deploy/test/seed_legacy_db.py` 构造"真实 1.x 遗留库"，用于验证
--       1.x → 2.0 平滑升级路径。
--
-- 来源：db.py 中已删除的 `SCHEMA_MYSQL` 常量（原样拷贝，2026-12-07）。
-- 注意：**生产不要执行本文件**。2.0 的唯一 schema 源是
--       `deploy/schema/schema_2_0.sql`。本文件是冻结的历史快照，不再演进。
--
-- 与 2.0 的差异（正是升级迁移要补的）：
--   runs        缺 is_trading_day / skipped_reason
--   predictions 缺 target_date / confidence_score / run_type
--   news_items  缺 region / hash / rank / fetched_at
--   无 15 张 2.0 新表；无 7 个 2.0 新索引
-- ============================================================================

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
    KEY idx_runs_time (generated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS reports (
    run_id      VARCHAR(32) NOT NULL PRIMARY KEY,
    html        LONGTEXT,
    json_data   LONGTEXT,
    created_at  VARCHAR(32),
    CONSTRAINT fk_reports_run FOREIGN KEY (run_id) REFERENCES runs(run_id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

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
    UNIQUE KEY uq_pred (run_id, code, market),
    KEY idx_pred_code (code, market),
    KEY idx_pred_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS news_items (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    run_id      VARCHAR(32),
    news_time   VARCHAR(32),
    title       VARCHAR(512),
    summary     TEXT,
    url         VARCHAR(512),
    source      VARCHAR(64),
    KEY idx_news_run (run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
