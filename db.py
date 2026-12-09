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
import logging
import os
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

import config as C  # noqa: F401  保留：外部脚本与后续 DAO 可能依赖 db.C 访问配置
import db_schema

log = logging.getLogger("db")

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
        # 会话时区钉死 +08:00：SQL 里的 NOW() / CURRENT_TIMESTAMP 必须和 Python 侧
        # C.now_bj() 同一口径。MySQL 默认 time_zone=SYSTEM，容器跑在 UTC 下 NOW()
        # 会少 8 小时，和 Python 写入的 fetched_at/ts 混用会让「近 24 小时」这类
        # 窗口条件整体偏移一天。写在这里而不是只靠容器 TZ，是为了连外部 RDS 时同样成立。
        init_command="SET time_zone = '+08:00'",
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

    建表后会**顺带播种管理员账号**（库为空时才用环境变量口令建第一条）。
    放在这里是因为 webapp / worker / cron / 验收脚本都会先调 init_db，
    不必四处记得"还要再建个账号"。
    """
    with get_conn() as conn:
        stats = db_schema.ensure_schema(conn)
    _bootstrap_admin()
    return stats


def _bootstrap_admin() -> None:
    """首启播种，失败只告警不抛——不能因为账号表出问题就把整个服务拦死。

    真正的"拒绝启动"判断在 `config.validate_security()` 之后的登录路径：
    库空 + 环境变量也空时，`ensure_admin_user` 返回 `empty`，登录一律失败并提示。
    """
    try:
        state = ensure_admin_user(C.ADMIN_USER, C.ADMIN_PASSWORD, note="首次启动自动创建")
    except Exception as e:  # noqa: BLE001
        log.warning("管理员账号播种失败（不影响读路径）: %s", e)
        return
    if state == "created":
        log.warning("已用环境变量口令创建管理员账号 %s（建议登录后立即改密）", C.ADMIN_USER)
    elif state == "weak":
        log.error("SF_ADMIN_PASSWORD 少于 %d 位，拒绝用于播种账号——过不了这道坎"
                  "就等于把弱口令直接推上生产。请换成足够长的口令后重启。",
                  ADMIN_PASSWORD_MIN_LEN)
    elif state == "empty":
        log.error("库内无任何登录账号，且未设置 SF_ADMIN_PASSWORD —— 无法登录。"
                  "请设置环境变量后重启完成首次播种。")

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
                 target_date, confidence_score, run_type, gap_count, gaps_json)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    direction=VALUES(direction), confidence=VALUES(confidence),
                    composite_score=VALUES(composite_score), brief=VALUES(brief),
                    price_at_pred=VALUES(price_at_pred),
                    target_date=VALUES(target_date),
                    confidence_score=VALUES(confidence_score),
                    run_type=VALUES(run_type),
                    gap_count=VALUES(gap_count), gaps_json=VALUES(gaps_json)""", (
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
                # 预测栏「仅看有缺口」筛选依据：三层数据缺口原样落库，不做压缩
                len(cv.get("gaps") or []),
                json.dumps(cv.get("gaps") or [], ensure_ascii=False),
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


# ============================================================
# 消息栏（PRD §5.2）
# ============================================================
# 消息栏批次用 `bar_YYYYmmdd_HHMM` 作为 run_id，与 pipeline 的期号（20261208_220000）
# 天然区分。所有读写都靠 `LEFT(run_id, 4) = 'bar_'` 圈定范围，
# 这样 pipeline 归档的新闻与消息栏榜单互不干扰。
BAR_RUN_PREFIX = "bar_"


def upsert_bar_news(items: List[Dict[str, Any]]) -> int:
    """消息栏批次落库（幂等）。

    同 `title_hash` 只留最早一条：标题/来源/链接/news_time **不被后来者覆盖**
    （PRD §5.2.3「同事件多源保留最早来源」），只刷新当前榜单名次与抓取时间——
    `fetched_at` 因此兼作"最近一次仍在榜"的心跳，用于榜单 24h 活跃窗口判断。
    """
    if not items:
        return 0
    n = 0
    with get_conn() as conn:
        for it in items:
            _exec(conn, """
                INSERT INTO news_items
                    (run_id, news_time, title, summary, url, source, region,
                     hash, title_hash, `rank`, fetched_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    run_id=VALUES(run_id), `rank`=VALUES(`rank`),
                    fetched_at=VALUES(fetched_at)
            """, (
                it.get("run_id"), it.get("news_time"), it.get("title"),
                it.get("summary"), it.get("url"), it.get("source"),
                it.get("region"), it.get("hash"), it.get("title_hash"),
                it.get("rank"), it.get("fetched_at"),
            ))
            n += 1
    return n


def list_bar_news(region: str, limit: int = 10, hours: int = 24) -> List[Dict]:
    """当前榜单：该区域最近 24h 内仍在榜的新闻，按发布时间倒序。

    用 `fetched_at` 而非 `news_time` 划窗口：被挤出 TOP10 的条目不再刷新心跳，
    24h 后自然退场；榜内条目每次拉取都会刷新，因此不会被误清。
    """
    hours = max(1, int(hours))
    limit = max(1, min(int(limit), 50))
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT news_time, title, summary, url, source, region, `rank`, fetched_at
            FROM news_items
            WHERE region = %s AND LEFT(run_id, 4) = 'bar_'
              AND fetched_at >= NOW() - INTERVAL %s HOUR
            ORDER BY news_time DESC, id DESC
            LIMIT %s
        """, (region, hours, limit))
        return _rows(cur)


def bar_news_meta() -> Dict[str, Any]:
    """最近一次拉取时点与样本数（前端显示"最后拉取时间"用）"""
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT MAX(fetched_at) AS last_fetch, COUNT(*) AS n
            FROM news_items WHERE LEFT(run_id, 4) = 'bar_'
        """)
        rows = _rows(cur)
    row = rows[0] if rows else {}
    last = row.get("last_fetch")
    return {
        "last_fetch": last.strftime("%Y-%m-%d %H:%M:%S") if hasattr(last, "strftime") else last,
        "count": row.get("n") or 0,
    }


def cleanup_bar_news(days: int = 7) -> int:
    """清理 7 天前的消息栏条目（PRD §5.2.3「保留 7 天，每日清理」）"""
    days = max(1, int(days))
    with get_conn() as conn:
        cur = _exec(conn, """
            DELETE FROM news_items
            WHERE LEFT(run_id, 4) = 'bar_'
              AND fetched_at < NOW() - INTERVAL %s DAY
        """, (days,))
        return cur.rowcount or 0


def upsert_klines(code: str, market: str, rows: List[Dict[str, Any]],
                  fq_type: str = "hfq") -> int:
    """批量写入日线 K 线（按 code+market+date 幂等覆盖），返回写入行数。

    口径约定：量化回测统一使用 fq_type='hfq'（后复权）——后复权历史值不随新增
    除权事件变动，适合长期积累；前复权值会在每次除权后整体重算，落库会产生
    新旧口径混杂。rows 为 fetch_kline 返回结构 [{date, open, close, high, low, volume}]。

    **连续性守卫（2026-12-08 实测教训）**：上游 provider 的 `fq` 标记不足以信任。
    除权除息日盘后，腾讯 `hfqday` 的**当日那根在复权因子结算前仍是不复权原值**，
    此时 provider 会如实回 `fq="hfq"`，落库就把"半截不复权价"写进后复权序列
    （实测 SZ.000034 12-08 写入 50.15，正确后复权值应为 97.359，比值 0.476）。
    所以落库前再校验一次**序列内最后一根的相邻比值**：后复权序列本该连续，
    比值落在 0.5~2.0 之外一律拒写并告警——宁可当日缺一根，不留错的一根。
    """
    if not rows:
        return 0
    if fq_type == "hfq" and len(rows) >= 2:
        last, prev = rows[-1], rows[-2]
        try:
            lc, pc = float(last.get("close") or 0), float(prev.get("close") or 0)
        except (TypeError, ValueError):
            lc = pc = 0.0
        if lc and pc and not (0.5 <= lc / pc <= 2.0):
            log.warning(
                "K线口径异常，拒绝落库 %s.%s %s: 收盘 %.3f vs 前日 %.3f（比值 %.3f）"
                "——疑似除权日盘后复权因子未结算，等下次运行再补",
                market, code, last.get("date"), lc, pc, lc / pc)
            return 0
    now = C.now_bj().strftime("%Y-%m-%d %H:%M:%S")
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
    """批量同步全量个股主数据。rows: [{code, market, name, name_pinyin, ...}]

    **is_hot / hot_rank / hot_source 是全覆盖语义**：调用方必须为每一行给出完整的热点
    判定（不热就是 0 / NULL），否则上一轮的热点标记会被原值覆盖不全而残留。
    同步脚本在热点池拉取失败时**必须中止整轮同步**（而不是写入一堆 is_hot=0），
    否则股票池默认列表会被清空——这条约束由 sync_stock_master.py 保证。
    """
    if not rows:
        return 0
    params = [(
        r["code"], r["market"], r.get("name") or "",
        r.get("name_pinyin"), r.get("name_en"),
        r.get("currency") or "CNY", r.get("industry"), r.get("lot_size"),
        r.get("list_date"), r.get("delist_date"), int(bool(r.get("is_st", 0))),
        r.get("status") or "active", int(bool(r.get("is_hot", 0))), r.get("hot_rank"),
        r.get("hot_source"), r.get("synced_at"),
    ) for r in rows if r.get("code") and r.get("market")]
    if not params:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        # 英文名 / 行业 / 每手股数 / 上市日 取不到时用 COALESCE 保留原值，不被 NULL 洗掉
        cur.executemany("""INSERT INTO stock_master
            (code, market, name, name_pinyin, name_en, currency, industry, lot_size,
             list_date, delist_date, is_st, status, is_hot, hot_rank, hot_source, synced_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                name=VALUES(name), name_pinyin=VALUES(name_pinyin),
                name_en=COALESCE(VALUES(name_en), name_en),
                currency=VALUES(currency),
                industry=COALESCE(VALUES(industry), industry),
                lot_size=COALESCE(VALUES(lot_size), lot_size),
                list_date=COALESCE(VALUES(list_date), list_date),
                delist_date=VALUES(delist_date), is_st=VALUES(is_st),
                status=VALUES(status), is_hot=VALUES(is_hot),
                hot_rank=VALUES(hot_rank), hot_source=VALUES(hot_source),
                synced_at=VALUES(synced_at)""",
            params)
    return len(params)


def _market_clause(market: Any) -> Tuple[str, List[Any]]:
    """市场过滤片段。`market` 可传单值（'SH'）或序列（('SH','SZ','BJ')，A 股口径）。"""
    if not market:
        return "", []
    if isinstance(market, str):
        return " AND market=%s", [market]
    vals = [m for m in market if m]
    if not vals:
        return "", []
    return f" AND market IN ({','.join(['%s'] * len(vals))})", vals


def _status_clause(status: Any) -> str:
    """状态过滤片段。`status` 传 'all' 表示不过滤（含退市/停牌）。"""
    s = (status or "active")
    if isinstance(s, str) and s.strip().lower() == "all":
        return ""
    vals = [s] if isinstance(s, str) else [x for x in s if x]
    if not vals:
        return ""
    return f" AND status IN ({','.join(['%s'] * len(vals))})"


def _status_params(status: Any) -> List[Any]:
    s = (status or "active")
    if isinstance(s, str) and s.strip().lower() == "all":
        return []
    return [s] if isinstance(s, str) else [x for x in s if x]


def search_stocks(keyword: str, market: Any = "", limit: int = 50,
                  status: Any = "active") -> List[Dict]:
    """本地库实时搜索（代码 / 名称 / 行业 / 拼音首字母）。

    排序：代码前缀命中 → 热点股 → 热点名次 → 名称前缀命中 → 代码。
    「代码前缀」优先级最高，因为用户敲 `600` / `00700` 就是要找那只票。

    性能：code 走主键前缀、name_pinyin 走 idx_sm_pinyin 前缀、name/industry 走 LIKE。
    2 万级行数下 MySQL 全表 LIKE 仍在几十 ms 内，满足 PRD 的 P95 < 300ms。
    """
    kw = (keyword or "").strip()
    if not kw:
        return []
    like = f"%{kw}%"
    prefix = f"{kw}%"
    py = kw.upper()
    m_sql, m_params = _market_clause(market)
    sql = """SELECT code, market, name, name_pinyin, currency, industry,
                    lot_size, is_st, is_hot, hot_rank, hot_source, status, synced_at
             FROM stock_master
             WHERE 1=1
               AND (code LIKE %s OR name LIKE %s OR name_pinyin LIKE %s OR industry LIKE %s)""" \
        + m_sql + _status_clause(status)
    params: List[Any] = [prefix, like, f"{py}%", like] + m_params + _status_params(status)
    sql += """ ORDER BY (code LIKE %s) DESC, is_hot DESC,
                        hot_rank IS NULL, hot_rank ASC,
                        (name LIKE %s) DESC, code ASC
               LIMIT %s"""
    params.extend([prefix, prefix, limit])
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


def list_hot_stocks(market: Any = "", limit: int = 100, status: Any = "active") -> List[Dict]:
    """股票池默认展示的热点股"""
    m_sql, m_params = _market_clause(market)
    sql = """SELECT code, market, name, name_pinyin, currency, industry,
                    lot_size, is_st, is_hot, hot_rank, hot_source, status, synced_at
             FROM stock_master WHERE is_hot=1""" + m_sql + _status_clause(status)
    params: List[Any] = list(m_params) + _status_params(status)
    sql += " ORDER BY hot_rank IS NULL, hot_rank ASC, code ASC LIMIT %s"
    params.append(limit)
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


def list_stocks(market: Any = "", limit: int = 50, offset: int = 0,
                sort: str = "code", order: str = "asc",
                status: Any = "active") -> List[Dict]:
    """全量列表分页（不含热度过滤），供股票池「全部」TAB 使用。

    `sort` 走白名单映射，**不把前端字符串拼进 ORDER BY**。
    """
    sort_map = {
        "code": "code", "name": "name", "market": "market",
        "hot_rank": "hot_rank", "list_date": "list_date",
    }
    col = sort_map.get(sort, "code")
    direction = "DESC" if str(order).lower() == "desc" else "ASC"
    m_sql, m_params = _market_clause(market)
    sql = f"""SELECT code, market, name, name_pinyin, currency, industry,
                     lot_size, is_st, is_hot, hot_rank, hot_source, status, synced_at
              FROM stock_master WHERE 1=1""" + m_sql + _status_clause(status)
    params: List[Any] = list(m_params) + _status_params(status)
    sql += f" ORDER BY is_hot DESC, {col} {direction} LIMIT %s OFFSET %s"
    params.extend([limit, offset])
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


def count_stocks(market: Any = "", hot_only: bool = False, status: Any = "active") -> int:
    """列表总数（分页用）。"""
    m_sql, m_params = _market_clause(market)
    sql = "SELECT COUNT(*) AS n FROM stock_master WHERE 1=1" + m_sql + _status_clause(status)
    params: List[Any] = list(m_params) + _status_params(status)
    if hot_only:
        sql += " AND is_hot=1"
    with get_conn() as conn:
        rs = _rows(_exec(conn, sql, tuple(params)))
    return int(rs[0]["n"]) if rs else 0


def stock_master_stats() -> List[Dict]:
    """按市场统计主数据覆盖情况（同步脚本与验收脚本共用）。"""
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT market, COUNT(*) AS total,
                   SUM(status='active') AS active,
                   SUM(status='suspended') AS suspended,
                   SUM(status='delisted') AS delisted,
                   SUM(is_hot=1) AS hot,
                   SUM(is_st=1) AS st,
                   SUM(name_pinyin IS NOT NULL) AS with_pinyin,
                   MAX(synced_at) AS last_sync
            FROM stock_master GROUP BY market ORDER BY market""", ()))


def mark_delisted_by_sync(market: str, run_started_at: str) -> int:
    """把本轮同步**没出现**的 active 标的标为退市。

    `run_started_at` 是本轮写入 `synced_at` 的时间戳：本轮写过的行 synced_at >= 它，
    没出现的行还停留在旧时间。**只有该市场所有分页都成功时才允许调用**
    （半途失败会把大批正常标的误标退市），由 sync_stock_master.py 保证。

    `delist_date` 只在原本为空时写当天（真实退市日早已是过去，不覆盖已有值）。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            UPDATE stock_master
               SET status='delisted', delist_date=COALESCE(delist_date, CURDATE())
             WHERE market=%s AND status='active'
               AND (synced_at IS NULL OR synced_at < %s)""", (market, run_started_at))
        return cur.rowcount or 0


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


# ============================================================
# 预测栏：服务端分页 / 筛选 / 排序（PRD §5.3）
# ============================================================

# 市场筛选 → 库内 market 值。A 股含北交所（P0-5 修复后北交所全链路可用）
MARKET_FILTERS = {
    "a": ("SH", "SZ", "BJ"),
    "hk": ("HK",),
    "us": ("US",),
}

# 排序字段白名单：前端只传键名，绝不把裸字符串拼进 ORDER BY
SORT_FIELDS = {
    "composite_score": "p.composite_score",
    "change_pct": "q.change_pct",
    "confidence": "p.confidence_score",
    "price": "q.price",
    "code": "p.code",
}


def query_predictions(run_id: str, market: str = "", direction: str = "",
                      confidence: str = "", only_gap: bool = False,
                      sort: str = "composite_score", order: str = "desc",
                      page: int = 1, page_size: int = 20) -> Dict[str, Any]:
    """分页查询某一期的预测（联 quotes_snap 取现价/涨跌幅/PE/PB）。

    返回 {total, page, page_size, pages, items}
    """
    where = ["p.run_id = %s"]
    params: List[Any] = [run_id]

    mkt = (market or "").strip().lower()
    if mkt and mkt != "all":
        codes = MARKET_FILTERS.get(mkt)
        if not codes:
            raise ValueError(f"market 需为 all/{'/'.join(MARKET_FILTERS)}")
        where.append("p.market IN (" + ",".join(["%s"] * len(codes)) + ")")
        params.extend(codes)

    if direction and direction != "all":
        where.append("p.direction = %s")
        params.append(direction)

    if confidence and confidence != "all":
        where.append("p.confidence = %s")
        params.append(confidence)

    if only_gap:
        where.append("COALESCE(p.gap_count, 0) > 0")

    col = SORT_FIELDS.get((sort or "").strip()) or SORT_FIELDS["composite_score"]
    direc = "ASC" if (order or "").strip().lower() == "asc" else "DESC"
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 100))
    offset = (page - 1) * page_size

    base = """
        FROM predictions p
        LEFT JOIN quotes_snap q
               ON q.run_id = p.run_id AND q.code = p.code AND q.market = p.market
        WHERE """ + " AND ".join(where)

    with get_conn() as conn:
        total = (_rows(_exec(conn, "SELECT COUNT(*) AS n " + base, tuple(params))) or [{}])[0].get("n") or 0
        rows = _rows(_exec(conn, """
            SELECT p.code, p.market, p.name, p.direction, p.confidence,
                   p.confidence_score, p.composite_score, p.brief,
                   p.fund_score, p.fund_verdict, p.val_score, p.val_verdict,
                   p.tech_score, p.tech_verdict, p.price_at_pred, p.target_date,
                   COALESCE(p.gap_count, 0) AS gap_count, p.gaps_json,
                   q.price, q.change_pct, q.pe_ttm, q.pb
        """ + base + f" ORDER BY {col} {direc}, p.code ASC LIMIT %s OFFSET %s",
            tuple(params + [page_size, offset])))

    for r in rows:
        raw = r.pop("gaps_json", None)
        if raw:
            try:
                r["gaps"] = json.loads(raw)
            except (ValueError, TypeError):
                r["gaps"] = []
        else:
            r["gaps"] = []
        # 排序键可能为 NULL（缺 PE/PB/价格），前端需要区分"0"与"无数据"
        r["has_gap"] = bool(r.get("gap_count"))

    pages = (total + page_size - 1) // page_size if total else 0
    return {"total": total, "page": page, "page_size": page_size,
            "pages": pages, "items": rows}


def predictions_summary(run_id: str) -> Dict[str, Any]:
    """预测栏顶部概览：方向分布 / 置信度分布 / 样本数 / 缺口数（全期口径，不受分页影响）"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT direction, confidence, COUNT(*) AS n,
                   SUM(CASE WHEN COALESCE(gap_count,0) > 0 THEN 1 ELSE 0 END) AS gappers,
                   SUM(COALESCE(gap_count,0)) AS gap_items
            FROM predictions WHERE run_id = %s
            GROUP BY direction, confidence
        """, (run_id,)))

    dist: Dict[str, int] = {}
    conf_dist: Dict[str, int] = {}
    total = gappers = gap_items = 0
    for r in rows:
        n = int(r.get("n") or 0)
        total += n
        dist[r.get("direction") or "—"] = dist.get(r.get("direction") or "—", 0) + n
        conf_dist[r.get("confidence") or "—"] = conf_dist.get(r.get("confidence") or "—", 0) + n
        gappers += int(r.get("gappers") or 0)
        gap_items += int(r.get("gap_items") or 0)

    return {
        "n": total,
        "distribution": dist,
        "confidence_dist": conf_dist,
        "gap_stocks": gappers,      # 含数据缺口的标的数
        "gap_items": gap_items,     # 缺口条目总数
    }


# ============================================================
# 异步回测任务（bt_runs / bt_metrics / bt_equity / bt_trades / bt_per_stock）
# ============================================================

BT_METRIC_COLS = (
    "total_return_pct", "ann_return_pct", "max_drawdown_pct", "sharpe", "calmar",
    "buy_hold_pct", "excess_pct", "n_trades", "n_open", "win_rate_pct",
    "profit_factor", "avg_win_pct", "avg_loss_pct",
)

BT_RUN_STATUSES = ("pending", "running", "succeeded", "failed", "canceled")


def create_bt_run(cfg: Dict[str, Any]) -> int:
    """创建待执行的回测任务，返回 `bt_runs.id`。

    `params_json` 里除策略参数外还带 `indicator_version_id`（可复现关键）：
    回测必须绑定当时的指标参数快照，否则后续改阈值会让历史回测无法复现。
    """
    payload = json.dumps(cfg.get("params") or {}, ensure_ascii=False)
    universe = json.dumps(cfg.get("universe") or {}, ensure_ascii=False)
    with get_conn() as conn:
        cur = _exec(conn, """
            INSERT INTO bt_runs (name, type, strategy, params_json, universe_json,
                                 indicator_version_id, start_date, end_date, init_cash,
                                 commission, stamp_tax, slippage_bps, stop_loss_pct, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending')""", (
            cfg["name"], cfg["type"], cfg.get("strategy"), payload, universe,
            cfg.get("indicator_version_id"), cfg.get("start_date") or None,
            cfg.get("end_date") or None, float(cfg.get("init_cash") or 1_000_000),
            float(cfg.get("commission", 0.0003)), float(cfg.get("stamp_tax", 0.0005)),
            float(cfg.get("slippage_bps", 0.0)), float(cfg.get("stop_loss_pct", 0.0)),
        ))
        return int(cur.lastrowid)


def claim_next_bt_run() -> Optional[Dict[str, Any]]:
    """原子领取一个 pending 任务并置 running。

    `FOR UPDATE SKIP LOCKED`（MySQL 8.0）保证多 worker 并发时不会抢到同一条；
    没有它就得多加一把分布式锁，而本项目不想为这点并发引 Redis。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT id FROM bt_runs
             WHERE status='pending' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED""")
        rs = _rows(cur)
        if not rs:
            return None
        run_id = int(rs[0]["id"])
        _exec(conn, """UPDATE bt_runs
            SET status='running', started_at=NOW(), progress=1, error=NULL
            WHERE id=%s""", (run_id,))
        cur = _exec(conn, "SELECT * FROM bt_runs WHERE id=%s", (run_id,))
        return _rows(cur)[0] if cur else None


def update_bt_progress(run_id: int, progress: float) -> None:
    """进度回写（0-100）。worker 在长任务中定期调用，前端据此显示百分比。"""
    with get_conn() as conn:
        _exec(conn, "UPDATE bt_runs SET progress=%s WHERE id=%s AND status='running'",
              (round(min(max(float(progress), 0.0), 100.0), 1), run_id))


def finish_bt_run(run_id: int, status: str, error: str = "",
                  duration_sec: Optional[float] = None) -> None:
    """置终态。成功时 progress 拉满，失败保留当时的进度便于定位卡在哪一步。"""
    if status not in BT_RUN_STATUSES:
        raise ValueError(f"非法状态: {status}")
    with get_conn() as conn:
        _exec(conn, """UPDATE bt_runs
            SET status=%s, finished_at=NOW(), error=%s,
                duration_sec=COALESCE(%s, TIMESTAMPDIFF(MICROSECOND, started_at, NOW())/1000000),
                progress=IF(%s='succeeded', 100, progress)
            WHERE id=%s""",
              (status, (error or "")[:4000] or None, duration_sec, status, run_id))


def save_bt_result(run_id: int, metrics: Dict[str, Any],
                   equity: List[Dict[str, Any]],
                   trades: List[Dict[str, Any]],
                   per_stock: List[Dict[str, Any]]) -> Dict[str, int]:
    """一次性写入绩效 / 净值曲线 / 交易明细 / 分标的结果（同一事务）。

    **先删后写**：同一任务允许重跑（worker 崩溃后重新排队），旧结果必须清掉，
    否则主键冲突或残留脏行。
    """
    counts = {"equity": 0, "trades": 0, "per_stock": 0}
    with get_conn() as conn:
        _exec(conn, "DELETE FROM bt_equity WHERE run_id=%s", (run_id,))
        _exec(conn, "DELETE FROM bt_trades WHERE run_id=%s", (run_id,))
        _exec(conn, "DELETE FROM bt_per_stock WHERE run_id=%s", (run_id,))
        _exec(conn, "DELETE FROM bt_metrics WHERE run_id=%s", (run_id,))

        cols = ", ".join(BT_METRIC_COLS)
        ph = ", ".join(["%s"] * (len(BT_METRIC_COLS) + 1))
        _exec(conn, f"INSERT INTO bt_metrics (run_id, {cols}) VALUES ({ph})",
              tuple([run_id] + [metrics.get(c) for c in BT_METRIC_COLS]))

        if equity:
            cur = conn.cursor()
            cur.executemany("""INSERT INTO bt_equity (run_id, `date`, equity, bench_equity)
                VALUES (%s,%s,%s,%s)""", [
                (run_id, e["date"], e["equity"], e.get("bench_equity")) for e in equity
                if e.get("date")
            ])
            counts["equity"] = cur.rowcount or 0

        if trades:
            cur = conn.cursor()
            cur.executemany("""INSERT INTO bt_trades
                (run_id, seq, code, market, entry_date, entry_price, exit_date,
                 exit_price, shares, ret_pct, reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", [
                (run_id, i + 1, t.get("code"), t.get("market"),
                 t.get("entry_date"), t.get("entry_price"),
                 t.get("exit_date"), t.get("exit_price"),
                 t.get("shares"), t.get("ret_pct"), (t.get("reason") or "")[:64] or None)
                for i, t in enumerate(trades)
            ])
            counts["trades"] = cur.rowcount or 0

        if per_stock:
            cur = conn.cursor()
            cur.executemany("""INSERT INTO bt_per_stock
                (run_id, code, market, bars, n_preds, n_signals, n_bull, pred_return_pct,
                 buy_hold_pct, excess_pct, max_dd_pct, n_trades, win_rate)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", [
                (run_id, s["code"], s["market"], s.get("bars"), s.get("n_preds"),
                 s.get("n_signals"), s.get("n_bull"), s.get("pred_return_pct"),
                 s.get("buy_hold_pct"), s.get("excess_pct"), s.get("max_dd_pct"),
                 s.get("n_trades"), s.get("win_rate")) for s in per_stock
            ])
            counts["per_stock"] = cur.rowcount or 0
    return counts


def get_bt_run(run_id: int) -> Optional[Dict[str, Any]]:
    """任务详情（含绩效指标）。"""
    with get_conn() as conn:
        rs = _rows(_exec(conn, """
            SELECT r.*, m.total_return_pct, m.ann_return_pct, m.max_drawdown_pct,
                   m.sharpe, m.calmar, m.buy_hold_pct, m.excess_pct,
                   m.n_trades, m.n_open, m.win_rate_pct, m.profit_factor,
                   m.avg_win_pct, m.avg_loss_pct
              FROM bt_runs r LEFT JOIN bt_metrics m ON m.run_id=r.id
             WHERE r.id=%s""", (run_id,)))
    return rs[0] if rs else None


def list_bt_runs(status: str = "", type_: str = "", page: int = 1,
                 page_size: int = 20) -> Dict[str, Any]:
    """任务列表（分页）+ 总数。"""
    where, params = [], []
    if status:
        where.append("r.status=%s")
        params.append(status)
    if type_:
        where.append("r.type=%s")
        params.append(type_)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 100)
    with get_conn() as conn:
        total = _rows(_exec(conn, f"SELECT COUNT(*) AS n FROM bt_runs r{clause}",
                            tuple(params)))[0]["n"]
        items = _rows(_exec(conn, f"""
            SELECT r.*, m.total_return_pct, m.max_drawdown_pct, m.sharpe, m.win_rate_pct
              FROM bt_runs r LEFT JOIN bt_metrics m ON m.run_id=r.id
              {clause} ORDER BY r.id DESC LIMIT %s OFFSET %s""",
                            tuple(params) + (page_size, (page - 1) * page_size)))
    return {"total": int(total or 0), "page": page, "page_size": page_size, "items": items}


def get_predictions_for_backtest(code: str, market: str,
                                start: str = "", end: str = "") -> List[Dict]:
    """取标的的历史预测（pred 策略的信号源），按生成时间升序。

    只取方向与时间：`backtest.pred_positions()` 只需要这两个字段，
    多取会让 966 只 × 数百条预测的遍历多背几十 MB 无用字段。
    """
    sql = ("SELECT created_at, direction, confidence, target_date FROM predictions"
           " WHERE code=%s AND market=%s")
    params: List[Any] = [code, market]
    if start:
        sql += " AND DATE(created_at)>=%s"
        params.append(start)
    if end:
        sql += " AND DATE(created_at)<=%s"
        params.append(end)
    sql += " ORDER BY created_at"
    with get_conn() as conn:
        return _rows(_exec(conn, sql, tuple(params)))


def get_bt_equity(run_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT `date`, equity, bench_equity FROM bt_equity
             WHERE run_id=%s ORDER BY `date`""", (run_id,)))


def get_bt_trades(run_id: int, page: int = 1, page_size: int = 50) -> Dict[str, Any]:
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 50), 1), 500)
    with get_conn() as conn:
        total = _rows(_exec(conn, "SELECT COUNT(*) AS n FROM bt_trades WHERE run_id=%s",
                            (run_id,)))[0]["n"]
        items = _rows(_exec(conn, """
            SELECT seq, code, market, entry_date, entry_price, exit_date, exit_price,
                   shares, ret_pct, reason
              FROM bt_trades WHERE run_id=%s ORDER BY seq LIMIT %s OFFSET %s""",
                            (run_id, page_size, (page - 1) * page_size)))
    return {"total": int(total or 0), "page": page, "page_size": page_size, "items": items}


def get_bt_per_stock(run_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT * FROM bt_per_stock WHERE run_id=%s
             ORDER BY pred_return_pct IS NULL, pred_return_pct DESC""", (run_id,)))


def delete_bt_run(run_id: int) -> bool:
    """删除任务（bt_metrics/equity/trades/per_stock 靠外键 CASCADE 一起清）。"""
    with get_conn() as conn:
        cur = _exec(conn, "DELETE FROM bt_runs WHERE id=%s", (run_id,))
        return bool(cur.rowcount)


def requeue_stale_bt_runs(timeout_min: int = 30) -> int:
    """把卡在 running 超时的任务重新排队（worker 崩溃/重启后自救）。

    这是**唯一的自动重试入口**：任务不设人工重试次数上限，避免一次坏数据把
    队列堵死；失败原因写进 error，人工在列表页看得见。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            UPDATE bt_runs
               SET status='pending', progress=0, started_at=NULL,
                   error='上次执行超时（worker 可能已重启），已重新排队'
             WHERE status='running'
               AND (started_at IS NULL OR started_at < NOW() - INTERVAL %s MINUTE)""",
                    (int(timeout_min),))
        return cur.rowcount or 0


def bt_compare(run_ids: List[int]) -> Dict[str, Any]:
    """横向对比数据：指标表 + 曲线 + 参数/区间差异（PRD §8.2.4）。

    差异归因只列出**实际不同的字段**，相同项不啰嗦；参数从 params_json 摊平比对。
    """
    ids = [int(x) for x in (run_ids or [])][:5]      # PRD：2-5 组
    if len(ids) < 2:
        return {"error": "need_two_runs", "message": "至少选 2 组回测才能对比"}
    runs = []
    for rid in ids:
        r = get_bt_run(rid)
        if not r:
            return {"error": "not_found", "message": f"回测 {rid} 不存在"}
        try:
            r["params"] = json.loads(r.get("params_json") or "{}")
        except (TypeError, ValueError):
            r["params"] = {}
        try:
            r["universe"] = json.loads(r.get("universe_json") or "{}")
        except (TypeError, ValueError):
            r["universe"] = {}
        runs.append(r)

    # 差异归因：逐字段比对（参数 + 区间 + 费率）
    diff_keys = ["strategy", "start_date", "end_date", "init_cash",
                 "commission", "stamp_tax", "slippage_bps", "stop_loss_pct"]
    param_keys = sorted({k for r in runs for k in (r["params"] or {})})
    diffs: Dict[str, List[Any]] = {}
    for k in diff_keys + param_keys:
        vals = []
        for r in runs:
            vals.append(r["params"].get(k) if k in param_keys else r.get(k))
        if len({json.dumps(v, ensure_ascii=False, default=str) for v in vals}) > 1:
            diffs[k] = vals

    return {
        "runs": [{k: r.get(k) for k in (
            "id", "name", "type", "strategy", "start_date", "end_date",
            "init_cash", "commission", "stamp_tax", "slippage_bps", "stop_loss_pct",
            "status", "total_return_pct", "ann_return_pct", "max_drawdown_pct",
            "sharpe", "calmar", "buy_hold_pct", "excess_pct", "n_trades",
            "win_rate_pct", "profit_factor", "duration_sec")} | {"params": r["params"]}
            for r in runs],
        "equity": {str(r["id"]): get_bt_equity(r["id"]) for r in runs},
        "diffs": diffs,
    }


def list_task_logs(task_name: str = "", limit: int = 50) -> List[Dict]:
    """任务执行记录（PRD §9.3 可观测性）。"""
    return recent_task_logs(task_name, limit)


# ============================================================
# 登录账号（users）
# ============================================================
# 口令以 **werkzeug pbkdf2:sha256** 哈希落库（含每账号独立 salt），
# 明文只在播种那一刻从环境变量读一次，之后不落任何地方。

ADMIN_PASSWORD_MIN_LEN = 8      # 播种时的最低长度；更细的策略在 app/security.py


def _hash_password(password: str) -> str:
    from werkzeug.security import generate_password_hash
    return generate_password_hash(password, method="pbkdf2:sha256")


def check_password(password_hash: str, password: str) -> bool:
    """比对哈希。哈希为空/格式坏时返回 False，绝不放行。"""
    from werkzeug.security import check_password_hash
    if not password_hash or not password:
        return False
    try:
        return check_password_hash(password_hash, password)
    except (ValueError, TypeError):
        return False


def get_user(username: str) -> Optional[Dict[str, Any]]:
    """按用户名取账号（含 password_hash，供登录校验）。取不到返回 None。"""
    if not username:
        return None
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT id, username, password_hash, is_active, must_change,
                   note, created_at, updated_at, last_login_at
              FROM users WHERE username=%s""", (username,)))
    return rows[0] if rows else None


def count_users(active_only: bool = False) -> int:
    sql = "SELECT COUNT(*) AS n FROM users"
    if active_only:
        sql += " WHERE is_active=1"
    with get_conn() as conn:
        return int(_rows(_exec(conn, sql))[0]["n"] or 0)


def upsert_user(username: str, password_hash: str, note: str = "",
                must_change: int = 0) -> int:
    """插入或覆盖账号口令（按 username 唯一键）。

    **刻意覆盖而不是 COALESCE**：这是"设置口令"语义，调用方（改密 / 播种）
    明确要它生效，保留旧值等于改了个寂寞。
    """
    with get_conn() as conn:
        _exec(conn, """
            INSERT INTO users (username, password_hash, note, must_change)
            VALUES (%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                password_hash=VALUES(password_hash),
                note=COALESCE(NULLIF(VALUES(note), ''), note),
                must_change=VALUES(must_change),
                is_active=1""",
              (username, password_hash, note or None, int(must_change)))
        return int(_rows(_exec(conn, "SELECT id FROM users WHERE username=%s",
                               (username,)))[0]["id"])


def set_user_password(username: str, password: str, must_change: int = 0) -> int:
    """改密：明文进来，哈希出去。返回受影响行数（0 = 账号不存在）。"""
    with get_conn() as conn:
        cur = _exec(conn, """UPDATE users SET password_hash=%s, must_change=%s
                              WHERE username=%s""",
                    (_hash_password(password), int(must_change), username))
        return cur.rowcount or 0


def set_user_active(username: str, active: bool) -> int:
    with get_conn() as conn:
        cur = _exec(conn, "UPDATE users SET is_active=%s WHERE username=%s",
                    (1 if active else 0, username))
        return cur.rowcount or 0


def touch_user_login(username: str) -> None:
    with get_conn() as conn:
        _exec(conn, "UPDATE users SET last_login_at=NOW() WHERE username=%s", (username,))


def list_users() -> List[Dict[str, Any]]:
    """账号清单（**不含 password_hash**，供界面/排查用）。"""
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT id, username, is_active, must_change, note,
                   created_at, updated_at, last_login_at
              FROM users ORDER BY id"""))


def ensure_admin_user(username: str, password: str, note: str = "") -> str:
    """首次启动播种管理员账号。

    返回四种状态，调用方据此决定日志与是否放行：

    - `created`：库里没有账号，用环境变量口令建了第一条（must_change=1，提示改密）
    - `exists` ：库里已有账号，**环境变量一律不动库**——库是唯一权威
    - `weak`   ：库空但环境变量口令太短/是占位值，拒绝播种（别让弱口令上线）
    - `empty`  ：库空且没有口令，无法播种
    """
    if count_users() > 0:
        return "exists"
    if not password:
        return "empty"
    if len(password) < ADMIN_PASSWORD_MIN_LEN:
        return "weak"
    upsert_user(username, _hash_password(password), note=note or "首次启动自动创建",
                must_change=1)
    return "created"
