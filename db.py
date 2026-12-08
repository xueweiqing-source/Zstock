"""数据层：运行记录 / 股票池 / 预测 / 回测 / 快讯 / 报告

后端：**仅 MySQL**（2.0 决策 D11，已移除 SQLite）。
- 连接参数取环境变量 `DB_HOST` / `DB_PORT` / `DB_USER` / `DB_PASSWORD` / `DB_NAME`
- 未设置 `DB_HOST` 时**直接报错**，不再静默降级到 SQLite（避免"本地能跑生产炸"）
- 表结构唯一来源是 `deploy/schema/schema_2_0.sql`，由 `db_schema.ensure_schema()` 应用
- 升级已有库用 `python deploy/migrate_2_0.py`

SQL 约定：
- 占位符**统一写 `%s`**（pymysql 原生）。旧版的 `_q()` 全文替换 `?`→`%s` 已删除——
  它会把 JSON 文本里的字面量 `?` 一起替换掉，只在生产环境炸。
- upsert 统一用 `ON DUPLICATE KEY UPDATE`（原地更新）。旧版 SQLite 的
  `INSERT OR REPLACE` 是"先删后插"，会换 rowid、动自增主键、触发外键级联，语义不等价。

设计原则：
- 每期运行（run_id）为一个快照，预测结果落库以便回测
- 所有关键数字原样存储，不做二次加工，保证可追溯
- 回测字段（result_pct/hit）由后续运行回填
- 报告 HTML 一并入库，`mysqldump` 即完整备份
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional

import config as C  # noqa: F401  保留：外部脚本与后续 DAO 可能依赖 db.C 访问配置
import db_schema

# ---------- 连接参数 ----------
DB_HOST = os.environ.get("DB_HOST", "").strip()
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_USER = os.environ.get("DB_USER", "zstock")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
DB_NAME = os.environ.get("DB_NAME", "zstock")


# ============================================================
# 连接与游标
# ============================================================

@contextmanager
def get_conn():
    """统一连接入口，返回 dict 行的游标上下文。

    未配置 DB_HOST 时抛 RuntimeError —— 2.0 不再提供 SQLite 兜底。
    """
    if not DB_HOST:
        raise RuntimeError(
            "未设置 DB_HOST。Zstock 2.0 仅支持 MySQL，不再提供 SQLite 兜底。\n"
            "  本地开发：docker run -d --name zstock-mysql -e MYSQL_ROOT_PASSWORD=xxx "
            "-e MYSQL_DATABASE=zstock -e MYSQL_USER=zstock -e MYSQL_PASSWORD=xxx "
            "-p 3306:3306 mysql:8.0.41\n"
            "  然后 export DB_HOST=127.0.0.1 DB_USER=zstock DB_PASSWORD=xxx DB_NAME=zstock"
        )
    import pymysql
    from pymysql.cursors import DictCursor
    conn = pymysql.connect(
        host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASSWORD,
        database=DB_NAME, charset="utf8mb4", cursorclass=DictCursor,
        autocommit=False, connect_timeout=10,
    )
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()



def _rows(cur) -> List[Dict]:
    """把游标结果统一成 list[dict]"""
    rs = cur.fetchall()
    out = []
    for r in rs:
        out.append(dict(r) if not isinstance(r, dict) else r)
    return out


def _exec(conn, sql: str, params: tuple = ()):
    """执行 SQL。占位符必须是 `%s`（pymysql 原生），不再做 `?` 转换。"""
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur


# ============================================================
# 建表（schema 单一源）
# ============================================================

def init_db() -> "db_schema.SchemaStats":
    """确保表结构就位（幂等）。

    唯一 schema 源是 `deploy/schema/schema_2_0.sql`，由 `db_schema.ensure_schema()` 应用：
    - 建表用 CREATE TABLE IF NOT EXISTS
    - 加列/加索引先查 information_schema（MySQL 8.0 不支持 IF NOT EXISTS 语法）

    升级已有 1.x 库请用 `python deploy/migrate_2_0.py`（带校验、种子数据与报告）。
    """
    with get_conn() as conn:
        return db_schema.ensure_schema(conn)

# ============================================================
# 写入
# ============================================================

def save_run(result: Dict[str, Any]) -> None:
    """落库一期完整运行结果（runs / reports / pool_items / predictions / quotes_snap / news_items）

    2.0 新增列（P0 修复）：
    - runs.is_trading_day / skipped_reason      —— P0-1 交易日守卫，由 meta 提供
    - predictions.target_date                   —— P0-1 回测对账基准，由 meta 提供
    - predictions.confidence_score              —— P0-3 分析层已算，原先未落库
    - predictions.run_type                      —— 区分 scheduled / manual / backfill
    - news_items.region / hash / rank / fetched_at —— 消息栏国内外分栏 + TOP10 + 去重
    """
    meta = result["meta"]
    market = result.get("market_forecast") or {}
    sent = market.get("sentiment") or {}
    pool = result.get("pool") or {}
    stocks = result.get("stocks") or []
    news = result.get("news") or {}

    run_type = meta.get("run_type") or "scheduled"

    with get_conn() as conn:
        # ---------- runs ----------
        _exec(conn, """
            INSERT INTO runs (run_id, generated_at, weekday, news_window,
                              market_trend, market_score, market_factors, market_risks,
                              sentiment_score, sentiment_label, news_count, stock_count, notes,
                              is_trading_day, skipped_reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                generated_at=VALUES(generated_at), weekday=VALUES(weekday),
                news_window=VALUES(news_window), market_trend=VALUES(market_trend),
                market_score=VALUES(market_score), market_factors=VALUES(market_factors),
                market_risks=VALUES(market_risks), sentiment_score=VALUES(sentiment_score),
                sentiment_label=VALUES(sentiment_label), news_count=VALUES(news_count),
                stock_count=VALUES(stock_count), notes=VALUES(notes),
                is_trading_day=VALUES(is_trading_day), skipped_reason=VALUES(skipped_reason)
        """, (
            meta["run_id"], meta["generated_at"], meta.get("run_weekday"),
            meta.get("news_window"), market.get("trend"), market.get("composite_score"),
            json.dumps(market.get("factors") or [], ensure_ascii=False),
            json.dumps(market.get("risks") or [], ensure_ascii=False),
            sent.get("score"), sent.get("label"),
            news.get("count"), len(stocks),
            json.dumps(pool.get("notes") or [], ensure_ascii=False),
            meta.get("is_trading_day"), meta.get("skipped_reason"),
        ))

        # ---------- reports（HTML + JSON 一并入库）----------
        html = result.get("_html_text") or ""
        json_text = result.get("_json_text") or ""
        if html or json_text:
            _exec(conn, """
                INSERT INTO reports (run_id, html, json_data, created_at)
                VALUES (%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE html=VALUES(html), json_data=VALUES(json_data)
            """, (meta["run_id"], html, json_text, meta["generated_at"]))

        # ---------- pool_items ----------
        for item in pool.get("pool_a", []) + pool.get("pool_hk", []):
            _exec(conn, """INSERT INTO pool_items
                (run_id, code, market, name, `rank`, sources, sources_detail, tags, fetched_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE name=VALUES(name), `rank`=VALUES(`rank`)""", (
                meta["run_id"], item["code"], item["market"], item.get("name"),
                item.get("rank"),
                json.dumps(item.get("sources") or [], ensure_ascii=False),
                json.dumps(item.get("sources_detail") or [], ensure_ascii=False),
                json.dumps(item.get("tags") or [], ensure_ascii=False),
                pool.get("fetched_at"),
            ))

        # ---------- predictions + quotes_snap ----------
        for s in stocks:
            cv = s.get("cross") or {}
            fund = s.get("fundamental") or {}
            val = s.get("valuation") or {}
            tech = s.get("technical") or {}
            q = s.get("quote") or {}
            ts = s.get("tech_summary") or {}
            _exec(conn, """INSERT INTO predictions
                (run_id, code, market, name, direction, confidence, composite_score, brief,
                 fund_score, fund_verdict, fund_dir,
                 val_score, val_verdict, val_dir,
                 tech_score, tech_verdict, tech_dir,
                 price_at_pred, created_at,
                 target_date, confidence_score, run_type)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    direction=VALUES(direction), confidence=VALUES(confidence),
                    composite_score=VALUES(composite_score), brief=VALUES(brief),
                    price_at_pred=VALUES(price_at_pred),
                    target_date=VALUES(target_date),
                    confidence_score=VALUES(confidence_score),
                    run_type=VALUES(run_type)""", (
                meta["run_id"], s["code"], s["market"], s.get("name"),
                cv.get("direction"), cv.get("confidence"), cv.get("composite_score"),
                s.get("brief"),
                fund.get("score"), fund.get("verdict"), fund.get("direction"),
                val.get("score"), val.get("verdict"), val.get("direction"),
                tech.get("score"), tech.get("verdict"), tech.get("direction"),
                q.get("price"), meta["generated_at"],
                # P0-1：优先用个股自带的 target_date（A股/港股日历不同），否则回退 meta
                s.get("target_date") or meta.get("target_date"),
                cv.get("confidence_score"),              # P0-3：数值化置信度
                run_type,
            ))

            _exec(conn, """INSERT INTO quotes_snap
                (run_id, code, market, price, change_pct, pe_ttm, pb,
                 ma20, ma60, rsi14, macd_hist, pos_52w, chg_5d)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE price=VALUES(price), change_pct=VALUES(change_pct)""", (
                meta["run_id"], s["code"], s["market"],
                q.get("price"), q.get("change_pct"), q.get("pe_ttm"), q.get("pb"),
                ts.get("ma20"), ts.get("ma60"), ts.get("rsi14"),
                ts.get("macd_hist"), ts.get("pos_52w"), ts.get("chg_5d"),
            ))

        # ---------- news_items ----------
        for n in (result.get("news_list") or []):
            title = (n.get("title") or "")[:500]
            url = n.get("url")
            _exec(conn, """INSERT INTO news_items
                (run_id, news_time, title, summary, url, source,
                 region, hash, `rank`, fetched_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (
                meta["run_id"], n.get("time"), title,
                (n.get("summary") or "")[:2000], url, n.get("source"),
                n.get("region") or "domestic",
                news_hash(title, url),
                n.get("rank"),
                n.get("fetched_at") or meta["generated_at"],
            ))


def news_hash(title: str, url: str | None) -> str:
    """新闻去重指纹：标题 + 链接的 SHA256（消息栏跨期去重用）"""
    import hashlib
    raw = f"{(title or '').strip()}|{(url or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def upsert_klines(code: str, market: str, rows: List[Dict[str, Any]],
                  fq_type: str = "hfq") -> int:
    """批量写入日线 K 线（按 code+market+date 幂等覆盖），返回写入行数。

    口径约定：量化回测统一使用 fq_type='hfq'（后复权）——后复权历史值不随新增
    除权事件变动，适合长期积累；前复权值会在每次除权后整体重算，落库会产生
    新旧口径混杂。rows 为 fetch_kline 返回结构 [{date, open, close, high, low, volume}]。
    """
    if not rows:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params = [(
        code, market, r["date"], r.get("open"), r.get("high"), r.get("low"),
        r.get("close"), r.get("volume"), fq_type, now,
    ) for r in rows if r.get("date")]
    if not params:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("""INSERT INTO klines
            (code, market, `date`, open, high, low, close, volume, fq_type, updated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                open=VALUES(open), high=VALUES(high), low=VALUES(low),
                close=VALUES(close), volume=VALUES(volume),
                fq_type=VALUES(fq_type), updated_at=VALUES(updated_at)""", params)
    return len(params)


# ============================================================
# 查询
# ============================================================

def list_runs(limit: int = 30) -> List[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, "SELECT * FROM runs ORDER BY generated_at DESC LIMIT %s", (limit,))
        return _rows(cur)


def get_run(run_id: str) -> Optional[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, "SELECT * FROM runs WHERE run_id=%s", (run_id,))
        rs = _rows(cur)
        return rs[0] if rs else None


def get_report_html(run_id: str) -> Optional[str]:
    with get_conn() as conn:
        cur = _exec(conn, "SELECT html FROM reports WHERE run_id=%s", (run_id,))
        rs = _rows(cur)
        return rs[0].get("html") if rs else None


def get_run_predictions(run_id: str) -> List[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT p.*, q.price, q.change_pct, q.pe_ttm, q.pb, q.ma20, q.ma60,
                   q.rsi14, q.macd_hist, q.pos_52w, q.chg_5d
            FROM predictions p
            LEFT JOIN quotes_snap q
              ON p.run_id=q.run_id AND p.code=q.code AND p.market=q.market
            WHERE p.run_id=%s
            ORDER BY p.composite_score DESC""", (run_id,))
        return _rows(cur)


def get_stock_history(code: str, market: str, limit: int = 12) -> List[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT p.*, r.generated_at, r.market_trend, r.weekday,
                   q.price, q.change_pct, q.pe_ttm, q.pb,
                   q.ma20, q.ma60, q.rsi14, q.macd_hist, q.pos_52w, q.chg_5d
            FROM predictions p
            JOIN runs r ON p.run_id=r.run_id
            LEFT JOIN quotes_snap q
              ON p.run_id=q.run_id AND p.code=q.code AND p.market=q.market
            WHERE p.code=%s AND p.market=%s
            ORDER BY r.generated_at DESC LIMIT %s""", (code, market, limit))
        return _rows(cur)


def get_stock_pool_info(run_id: str, code: str, market: str) -> Optional[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, "SELECT * FROM pool_items WHERE run_id=%s AND code=%s AND market=%s",
                    (run_id, code, market))
        rs = _rows(cur)
        return rs[0] if rs else None


def list_unverified_predictions(before_run_id: str) -> List[Dict]:
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT * FROM predictions
            WHERE result_pct IS NULL AND run_id < %s
            ORDER BY run_id""", (before_run_id,))
        return _rows(cur)


def record_result(pred_id: int, result_pct: float, hit: int, result_date: str):
    with get_conn() as conn:
        _exec(conn, "UPDATE predictions SET result_pct=%s, hit=%s, result_date=%s WHERE id=%s",
              (result_pct, hit, result_date, pred_id))


def backtest_summary() -> Dict[str, Any]:
    with get_conn() as conn:
        cur = _exec(conn,
            "SELECT direction, confidence, market, hit, result_pct FROM predictions WHERE hit IS NOT NULL")
        rows = _rows(cur)

        def _stat(items):
            n = len(items)
            if n == 0:
                return {"n": 0, "hit": 0, "rate": None, "avg_pct": None}
            hits = sum(1 for x in items if x["hit"] == 1)
            pcts = [x["result_pct"] for x in items if x["result_pct"] is not None]
            return {
                "n": n, "hit": hits,
                "rate": round(hits / n * 100, 1),
                "avg_pct": round(sum(pcts) / len(pcts), 2) if pcts else None,
            }

        by_dir = {d: _stat([x for x in rows if x["direction"] == d])
                  for d in ("看涨", "看跌", "震荡")}
        by_conf = {c: _stat([x for x in rows if x["confidence"] == c])
                   for c in ("高", "中", "低")}
        by_mkt = {m: _stat([x for x in rows if x["market"] == m])
                  for m in ("SH", "SZ", "BJ", "HK")}

        return {
            "total": _stat(rows),
            "by_direction": by_dir,
            "by_confidence": by_conf,
            "by_market": by_mkt,
        }


# ============================================================
# K 线历史（量化底座）
# ============================================================

def get_klines(code: str, market: str, start: str = "", end: str = "",
               limit: int = 0) -> List[Dict]:
    """取单只标的日线，返回按日期升序。start/end 为 'YYYY-MM-DD'（含端点）。

    limit>0 时取**最近** N 根再升序输出（K 线取数惯例是"最近 N 根"，
    不是最早的 N 根）；limit=0 不限行数。
    """
    sql = "SELECT `date`, open, high, low, close, volume, fq_type FROM klines WHERE code=%s AND market=%s"
    params: List[Any] = [code, market]
    if start:
        sql += " AND `date`>=%s"
        params.append(start)
    if end:
        sql += " AND `date`<=%s"
        params.append(end)
    if limit:
        sql += " ORDER BY `date` DESC LIMIT %s"
        params.append(limit)
    else:
        sql += " ORDER BY `date` ASC"
    with get_conn() as conn:
        cur = _exec(conn, sql, tuple(params))
        rows = _rows(cur)
    if limit:
        rows.reverse()          # DESC 取最近 N 根后转回升序输出
    return rows


def kline_coverage() -> List[Dict]:
    """各标的 K 线覆盖情况（date/行数），供回补进度与体检使用"""
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT code, market, MIN(`date`) AS min_date, MAX(`date`) AS max_date,
                   COUNT(*) AS bars, MAX(updated_at) AS last_write
            FROM klines GROUP BY code, market
            ORDER BY market, code""")
        return _rows(cur)


# ============================================================
# 交易日历（P0-1 交易日守卫的数据依据）
# ============================================================

def is_trading_day(market: str, date_str: str) -> Optional[bool]:
    """查交易日历。返回 True/False；日历无记录时返回 None（调用方需自行兜底）。"""
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT is_trading_day FROM market_calendar
            WHERE market=%s AND `date`=%s LIMIT 1""", (market, date_str))
        rs = _rows(cur)
    if not rs:
        return None
    return bool(rs[0]["is_trading_day"])


def upsert_calendar(market: str, rows: List[Dict[str, Any]]) -> int:
    """批量写入交易日历。rows: [{date, is_trading_day, note}]"""
    if not rows:
        return 0
    params = [(market, r["date"], int(bool(r.get("is_trading_day", 1))), r.get("note"))
              for r in rows if r.get("date")]
    if not params:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("""INSERT INTO market_calendar (market, `date`, is_trading_day, note)
            VALUES (%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                is_trading_day=VALUES(is_trading_day), note=VALUES(note)""", params)
    return len(params)


def next_trading_day(market: str, date_str: str, limit: int = 15) -> Optional[str]:
    """取 date_str 之后最近一个交易日（用于算 predictions.target_date）

    日历无数据时返回 None —— 调用方必须处理，**不允许按"自然日+1"兜底**，
    否则周末/节假日会再次产出僵尸预测（P0-1 的根因）。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT `date` FROM market_calendar
            WHERE market=%s AND `date`>%s AND is_trading_day=1
            ORDER BY `date` ASC LIMIT %s""", (market, date_str, limit))
        rs = _rows(cur)
    if not rs:
        return None
    return str(rs[0]["date"])


def prev_trading_day(market: str, date_str: str, limit: int = 15) -> Optional[str]:
    """取 date_str 之前最近一个交易日（不含当天）。

    与 next_trading_day 对称：用于状态机算 last_trading_day（"最后交易日收盘价"的口径）。
    日历无数据时返回 None —— 调用方需降级，**不允许按"自然日-1"兜底**。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT `date` FROM market_calendar
            WHERE market=%s AND `date`<%s AND is_trading_day=1
            ORDER BY `date` DESC LIMIT %s""", (market, date_str, limit))
        rs = _rows(cur)
    if not rs:
        return None
    return str(rs[0]["date"])


# ============================================================
# 股票主数据（股票池全量个股 + 实时搜索底座）
# ============================================================

def upsert_stock_master(rows: List[Dict[str, Any]]) -> int:
    """批量同步全量个股主数据。rows: [{code, market, name, ...}]"""
    if not rows:
        return 0
    params = [(
        r["code"], r["market"], r.get("name") or "", r.get("currency") or "CNY",
        r.get("industry"), r.get("list_date"), r.get("delist_date"),
        r.get("status") or "active", int(bool(r.get("is_hot", 0))), r.get("hot_rank"),
    ) for r in rows if r.get("code") and r.get("market")]
    if not params:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("""INSERT INTO stock_master
            (code, market, name, currency, industry, list_date, delist_date,
             status, is_hot, hot_rank)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                name=VALUES(name), currency=VALUES(currency), industry=VALUES(industry),
                list_date=VALUES(list_date), delist_date=VALUES(delist_date),
                status=VALUES(status), is_hot=VALUES(is_hot), hot_rank=VALUES(hot_rank)""",
            params)
    return len(params)


def search_stocks(keyword: str, market: str = "", limit: int = 50) -> List[Dict]:
    """本地库实时搜索（代码 / 名称 / 行业模糊匹配）。

    排序：热点股优先 → 热点名次 → 代码。
    性能：code 命中走主键前缀、name 走 idx_sm_name；industry 无索引走全表 LIKE，
    万级行数下 MySQL 仍在几十 ms 内，满足 P95 < 300ms。
    """
    kw = (keyword or "").strip()
    if not kw:
        return []
    like = f"%{kw}%"
    sql = """SELECT code, market, name, currency, industry, is_hot, hot_rank
             FROM stock_master
             WHERE status='active'
               AND (code LIKE %s OR name LIKE %s OR industry LIKE %s)"""
    params: List[Any] = [like, like, like]
    if market:
        sql += " AND market=%s"
        params.append(market)
    sql += " ORDER BY is_hot DESC, hot_rank IS NULL, hot_rank ASC, code ASC LIMIT %s"
    params.append(limit)
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


def list_hot_stocks(market: str = "", limit: int = 100) -> List[Dict]:
    """股票池默认展示的热点股"""
    sql = """SELECT code, market, name, currency, industry, is_hot, hot_rank
             FROM stock_master WHERE status='active' AND is_hot=1"""
    params: List[Any] = []
    if market:
        sql += " AND market=%s"
        params.append(market)
    sql += " ORDER BY hot_rank IS NULL, hot_rank ASC, code ASC LIMIT %s"
    params.append(limit)
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


# ============================================================
# 任务执行日志（pipeline / worker / 消息栏抓取）
# ============================================================

def log_task_start(task_name: str, payload: Optional[Dict] = None) -> int:
    """记录任务开始，返回 task_logs.id 供 finish 时更新"""
    with get_conn() as conn:
        cur = _exec(conn, """INSERT INTO task_logs (task_name, status, started_at, payload_json)
            VALUES (%s,'running',NOW(),%s)""",
                    (task_name, json.dumps(payload or {}, ensure_ascii=False)))
        return cur.lastrowid


def log_task_finish(task_id: int, status: str, message: str = "") -> None:
    """更新任务结束状态。status: succeeded / failed / skipped"""
    with get_conn() as conn:
        _exec(conn, """UPDATE task_logs
            SET status=%s, finished_at=NOW(),
                duration_sec=TIMESTAMPDIFF(MICROSECOND, started_at, NOW())/1000000,
                message=%s
            WHERE id=%s""", (status, message[:2000], task_id))


def recent_task_logs(task_name: str = "", limit: int = 50) -> List[Dict]:
    sql = "SELECT * FROM task_logs"
    params: List[Any] = []
    if task_name:
        sql += " WHERE task_name=%s"
        params.append(task_name)
    sql += " ORDER BY started_at DESC, id DESC LIMIT %s"
    params.append(limit)
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))
