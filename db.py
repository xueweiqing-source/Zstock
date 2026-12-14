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
from typing import Any, Dict, List, Optional, Set, Tuple

import config as C  # noqa: F401  保留：外部脚本与后续 DAO 可能依赖 db.C 访问配置
import db_schema
# 模块级导入：`get_conn()` 里那份是局部 import，DAO 层要捕 `pymysql.err.IntegrityError`
# （唯一键冲突转可读提示）时拿不到局部名。pymysql 是硬依赖（2.0 只支持 MySQL）。
import pymysql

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
    # 默认自选分组播种（幂等，PRD §6.2.2：默认组不可删、无组标的回落此组）
    try:
        ensure_default_watch_group()
    except Exception as e:  # noqa: BLE001
        log.warning("默认自选分组播种失败: %s", e)
    # 指标版本首启播种（幂等）：无版本的 kind 用当前生效参数建 v1。
    # 失败只告警——读路径有默认值兜底，不能因为播种问题把服务拦死。
    try:
        seeded = ensure_indicator_seed()
        if seeded:
            log.info("指标版本播种: %s", seeded)
    except Exception as e:  # noqa: BLE001
        log.warning("指标版本播种失败（读路径回落默认值）: %s", e)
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
                              is_trading_day, skipped_reason,
                              engine, llm_used, engine_note)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                generated_at=VALUES(generated_at), weekday=VALUES(weekday),
                news_window=VALUES(news_window), market_trend=VALUES(market_trend),
                market_score=VALUES(market_score), market_factors=VALUES(market_factors),
                market_risks=VALUES(market_risks), sentiment_score=VALUES(sentiment_score),
                sentiment_label=VALUES(sentiment_label), news_count=VALUES(news_count),
                stock_count=VALUES(stock_count), notes=VALUES(notes),
                is_trading_day=VALUES(is_trading_day), skipped_reason=VALUES(skipped_reason),
                engine=VALUES(engine), llm_used=VALUES(llm_used), engine_note=VALUES(engine_note)
        """, (
            meta["run_id"], meta["generated_at"], meta.get("run_weekday"),
            meta.get("news_window"), market.get("trend"), market.get("composite_score"),
            json.dumps(market.get("factors") or [], ensure_ascii=False),
            json.dumps(market.get("risks") or [], ensure_ascii=False),
            sent.get("score"), sent.get("label"),
            news.get("count"), len(stocks),
            json.dumps(pool.get("notes") or [], ensure_ascii=False),
            meta.get("is_trading_day"), meta.get("skipped_reason"),
            # §9.1 引擎来源：取不到就落 NULL（未记录），**不默认成 rule**——
            # 非交易日压根没研判，历史期也没记过，假标 rule 等于编数据。
            (market.get("engine") or None),
            (None if market.get("llm_used") is None else (1 if market.get("llm_used") else 0)),
            (market.get("engine_note") or None),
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


def run_hit_stats(run_ids: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """按期的预测对账命中率（PRD §7 报告池列表列）。

    **三态必须分清，不能混成一个百分比**：
    - `settled=0`：本期一条都没对账（t+1 还没到、或目标日无行情）→ rate=None，
      前端显示「未对账」。这时报 0% 是假数据——没结算不等于全错。
    - `settled>0`：rate = hit/settled，分母是**已对账数**而非预测总数，
      否则部分对账的期会被未结算的那部分稀释。
    - 非交易日跳过期的 predictions 本就为空 → n_pred=0，同样 rate=None。

    另给 `avg_pct`（已对账标的的平均实际涨跌幅）与 `pending`（未对账条数），
    让「为什么还没命中率」在页面上说得清。
    """
    sql = """SELECT run_id,
                    COUNT(*)                  AS n_pred,
                    SUM(hit IS NOT NULL)      AS settled,
                    SUM(hit = 1)              AS hits,
                    AVG(result_pct)           AS avg_pct
               FROM predictions"""
    params: List[Any] = []
    if run_ids:
        sql += " WHERE run_id IN (" + ",".join(["%s"] * len(run_ids)) + ")"
        params = list(run_ids)
    sql += " GROUP BY run_id"
    with get_conn() as conn:
        rows = _rows(_exec(conn, sql, tuple(params)))
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        n = int(r["n_pred"] or 0)
        st = int(r["settled"] or 0)
        hi = int(r["hits"] or 0)
        avg = r["avg_pct"]
        out[r["run_id"]] = {
            "n_pred": n,
            "settled": st,
            "hits": hi,
            "pending": n - st,
            "rate": round(hi * 100.0 / st, 1) if st else None,
            "avg_pct": None if avg is None else round(float(avg), 2),
        }
    return out


def list_runs_with_hits(limit: int = 30) -> List[Dict]:
    """报告池列表：runs 各期 + 按期命中率（一次聚合，不做 N+1 查询）。"""
    runs = list_runs(limit)
    if not runs:
        return []
    stats = run_hit_stats([r["run_id"] for r in runs])
    empty = {"n_pred": 0, "settled": 0, "hits": 0, "pending": 0,
             "rate": None, "avg_pct": None}
    for r in runs:
        s = stats.get(r["run_id"]) or empty
        r["hit_stats"] = s
        # 平铺常用字段，前端表格直接取；未对账一律 None，不填 0
        r["hit_rate"] = s["rate"]
        r["hit_settled"] = s["settled"]
        r["hit_total"] = s["n_pred"]
    return runs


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


def list_unsettled_predictions(limit: int = 5000) -> List[Dict]:
    """全部待对账预测（不依赖"当前 run_id"，供独立结算任务使用）。

    与原 `list_unverified_predictions(before_run_id)` 的差别：
    - 原函数只在 pipeline 内部可用（用 run_id 字符串比较卡"本期之前"），
      而 pipeline 不跑就永远没人结算 —— 2026-12-11 实测 1645 条预测 100% 未对账。
    - 本函数不看 run_id：只要 result_pct 为空就纳入候选，最终仍由
      `session.can_settle()` 按"目标日是否已收盘"逐条把关，不会用错价格充数。
    - target_date 为空的历史行（1.x）仍然返回，由调用方按旧行为兜底并单独计数。
    """
    with get_conn() as conn:
        cur = _exec(conn, """
            SELECT id, run_id, code, market, direction, price_at_pred, target_date, created_at
              FROM predictions
             WHERE result_pct IS NULL
             ORDER BY run_id, id
             LIMIT %s""", (int(limit),))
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


# ---------- 指数日线（P0-5：休市/盘前「前 1 交易日开收」兜底） ----------

def upsert_index_daily(rows: List[Dict]) -> int:
    """写指数日线（幂等 upsert）。rows: [{code, market, date, open, high, low, close, volume, amount}]

    **0 值不写**：0 在指数口径下永远是"数据源此刻没给"，落库会把假值固化成历史。
    调用方（deploy/sync_index_daily.py）已在外层过滤，这里再兜一层。
    """
    if not rows:
        return 0
    n = 0
    with get_conn() as conn:
        for r in rows:
            if not r.get("code") or not r.get("market") or not r.get("date"):
                continue
            close = r.get("close")
            if close in (None, 0):
                continue
            _exec(conn, """
                INSERT INTO index_daily (code, market, `date`, `open`, high, low, close, volume, amount)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    `open`=COALESCE(VALUES(`open`), `open`),
                    high=COALESCE(VALUES(high), high),
                    low=COALESCE(VALUES(low), low),
                    close=VALUES(close),
                    volume=COALESCE(VALUES(volume), volume),
                    amount=COALESCE(VALUES(amount), amount)""",
                  (r["code"], r["market"], r["date"], r.get("open") or None,
                   r.get("high") or None, r.get("low") or None, close,
                   r.get("volume") or None, r.get("amount") or None))
            n += 1
    return n


def index_daily_tail(markets: List[str], per_key: int = 2) -> Dict[str, Dict]:
    """各指数最近 N 个交易日的日线，返回 {"<market>|<code>": {"date","open","close","prev_close"}}。

    一次查询取全部（窗口函数按 (market, code) 分区），避免 19 张卡片各查一次。
    `prev_close` 由"再往前一根的 close"推导 —— 表里不存 prev_close 列，
    休市时「昨收」就是上一个交易日的收盘价，这样不会出现两处口径不一致。
    """
    mk = [m for m in (markets or []) if m]
    if not mk:
        return {}
    ph = ",".join(["%s"] * len(mk))
    sql = f"""
        SELECT market, code, `date`, `open`, close, rn FROM (
            SELECT market, code, `date`, `open`, close,
                   ROW_NUMBER() OVER (PARTITION BY market, code ORDER BY `date` DESC) AS rn
              FROM index_daily
             WHERE market IN ({ph})
        ) t WHERE rn <= %s"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, sql, tuple(mk) + (int(per_key),)))
    out: Dict[str, Dict] = {}
    for r in rows:
        key = f'{r["market"]}|{r["code"]}'
        item = out.setdefault(key, {})
        if int(r["rn"]) == 1:
            item.update({"date": str(r["date"]), "open": r.get("open"),
                         "close": r.get("close")})
        elif int(r["rn"]) == 2:
            item["prev_close"] = r.get("close")
    return out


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


VALID_MARKETS = ("SH", "SZ", "BJ", "HK", "US")


def valid_stock_code(market: str, code: str) -> bool:
    """标的代码合法性（**全项目唯一口径**，个股 API / 自选池共用，避免两处漂移）。

    美股必须放开 `.` 与 `_`：
    - `BRK.B`：点号是股票类别（B 类股），不是交易所后缀，属于代码本身
    - `BRK_B`：东财清单里的写法，stock_master 实际落的是下划线
    一律 `code.isalnum()` 会把这两种全拒掉（个股页 400、加自选失败）。
    美股长度上限 12（实测有 4-5 位代码，也有更长的 ETF 代码）。
    """
    c = (code or "").strip()
    if not c:
        return False
    if (market or "").strip().upper() == "US":
        return len(c) <= 12 and all(ch.isalnum() or ch in "._" for ch in c)
    return c.isalnum() and len(c) <= 8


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


def get_stock_master(code: str, market: str) -> Optional[Dict]:
    """单只标的主数据（PRD §6.3 美股个股工作台回落用）。

    美股尚未纳入预测流水线，`get_stock_history` 必然为空；个股页要靠这个
    拿名称/币种/行业/热点标记，而不是整页 404。**不过滤 status**：
    退市/停牌标的也要能查看（页面如实标注状态），只是不给交易建议。
    """
    c = (code or "").strip()
    m = (market or "").strip().upper()
    if not c or not m:
        return None
    with get_conn() as conn:
        rs = _rows(_exec(conn, """
            SELECT code, market, name, name_pinyin, name_en, currency, industry,
                   lot_size, list_date, delist_date, is_st, is_hot, hot_rank,
                   hot_source, status, synced_at
              FROM stock_master WHERE code=%s AND market=%s""", (c, m)))
    return rs[0] if rs else None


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
# 自选池与分组（watchlist / watch_groups / watchlist_groups，PRD §6.2 / §6.4，D8 多分组）
# ============================================================
# 单用户系统（D2）：不带 user_id，全局一份。
# 多对多（D8）：watchlist 本体不含 group_id，关联在 watchlist_groups；
# 删自选 → watch_id 级联清关联；删分组 → group_id 级联只清关联，
# 随后把「无分组」的自选回落默认组（保证标的不丢，PRD §6.2.2 兜底规则）。

DEFAULT_GROUP_NAME = "默认分组"


def ensure_default_watch_group() -> Dict[str, Any]:
    """幂等播种默认分组（不可删）。已有默认组直接返回。"""
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE is_default=1 LIMIT 1"))
        if rs:
            return rs[0]
        # 同名组已存在但没标默认（异常态）：把它标为默认，不新建
        rs = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE name=%s",
                         (DEFAULT_GROUP_NAME,)))
        if rs:
            _exec(conn, "UPDATE watch_groups SET is_default=1 WHERE id=%s", (rs[0]["id"],))
            return get_watch_group(rs[0]["id"])
        cur = _exec(conn, """INSERT INTO watch_groups (name, sort_order, is_default)
            VALUES (%s, 0, 1)""", (DEFAULT_GROUP_NAME,))
        rs = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE id=%s", (cur.lastrowid,)))
    return rs[0]


def list_watch_groups() -> List[Dict[str, Any]]:
    """全部分组（默认组置顶，其余按 sort_order, id）+ 每组个股数。"""
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT g.*, COUNT(wg.watch_id) AS count
              FROM watch_groups g
              LEFT JOIN watchlist_groups wg ON wg.group_id=g.id
             GROUP BY g.id
             ORDER BY g.is_default DESC, g.sort_order, g.id""", ()))


def get_watch_group(group_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE id=%s", (int(group_id),)))
    return rs[0] if rs else None


def create_watch_group(name: str) -> Dict[str, Any]:
    """新建分组。重名抛 ValueError（UNIQUE 兜底）。"""
    name = (name or "").strip()[:64]
    if not name:
        raise ValueError("分组名不能为空")
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT id FROM watch_groups WHERE name=%s", (name,)))
        if rs:
            raise ValueError(f"分组「{name}」已存在")
        mx = _rows(_exec(conn, "SELECT COALESCE(MAX(sort_order),0) AS m FROM watch_groups"))[0]["m"]
        cur = _exec(conn, "INSERT INTO watch_groups (name, sort_order) VALUES (%s,%s)",
                    (name, int(mx) + 1))
        rs = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE id=%s", (cur.lastrowid,)))
    return rs[0]


def update_watch_group(group_id: int, name: Optional[str] = None,
                       sort_order: Optional[int] = None) -> Dict[str, Any]:
    """重命名 / 排序。默认组允许改名与排序，但 is_default 不变。"""
    row = get_watch_group(group_id)
    if not row:
        raise ValueError(f"分组 {group_id} 不存在")
    sets, params = [], []
    if name is not None:
        name = name.strip()[:64]
        if not name:
            raise ValueError("分组名不能为空")
        with get_conn() as conn:
            dup = _rows(_exec(conn,
                "SELECT id FROM watch_groups WHERE name=%s AND id<>%s", (name, int(group_id))))
        if dup:
            raise ValueError(f"分组「{name}」已存在")
        sets.append("name=%s")
        params.append(name)
    if sort_order is not None:
        sets.append("sort_order=%s")
        params.append(int(sort_order))
    if sets:
        with get_conn() as conn:
            _exec(conn, f"UPDATE watch_groups SET {', '.join(sets)} WHERE id=%s",
                  tuple(params) + (int(group_id),))
    return get_watch_group(group_id)


def _fallback_orphan_watches(conn) -> int:
    """把没有任何分组关联的自选回落默认组（兜底规则）。返回回落条数。"""
    default = _rows(_exec(conn, "SELECT id FROM watch_groups WHERE is_default=1 LIMIT 1"))
    if not default:
        return 0
    gid = default[0]["id"]
    cur = _exec(conn, """
        INSERT IGNORE INTO watchlist_groups (watch_id, group_id)
        SELECT w.id, %s FROM watchlist w
        LEFT JOIN watchlist_groups wg ON wg.watch_id=w.id
        WHERE wg.watch_id IS NULL""", (gid,))
    return cur.rowcount or 0


def delete_watch_group(group_id: int) -> Dict[str, Any]:
    """删除分组：只解除关联（FK 级联），不删自选本体；无组标的回落默认组。

    默认组不可删（抛 ValueError）。返回 {deleted, fallback} 供 API 透传。
    """
    row = get_watch_group(group_id)
    if not row:
        raise ValueError(f"分组 {group_id} 不存在")
    if row.get("is_default"):
        raise ValueError("默认分组不可删除")
    with get_conn() as conn:
        _exec(conn, "DELETE FROM watch_groups WHERE id=%s", (int(group_id),))
        n = _fallback_orphan_watches(conn)
    return {"deleted": row["name"], "fallback": n}


def _watch_group_ids(conn, watch_ids: List[int]) -> Dict[int, List[int]]:
    """批量取所属分组（一次查询，避免 N+1，PRD §10.1）。"""
    if not watch_ids:
        return {}
    ph = ",".join(["%s"] * len(watch_ids))
    rs = _rows(_exec(conn, f"""
        SELECT watch_id, group_id FROM watchlist_groups
         WHERE watch_id IN ({ph}) ORDER BY group_id""", tuple(watch_ids)))
    out: Dict[int, List[int]] = {wid: [] for wid in watch_ids}
    for r in rs:
        out[r["watch_id"]].append(r["group_id"])
    return out


def list_watchlist(group_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """自选列表（含 group_ids）。group_id=None 全部；按 sort_order, id 排序。"""
    with get_conn() as conn:
        if group_id is not None:
            rs = _rows(_exec(conn, """
                SELECT w.* FROM watchlist w
                JOIN watchlist_groups wg ON wg.watch_id=w.id
                WHERE wg.group_id=%s
                ORDER BY w.sort_order, w.id""", (int(group_id),)))
        else:
            rs = _rows(_exec(conn, "SELECT * FROM watchlist ORDER BY sort_order, id"))
        gids = _watch_group_ids(conn, [r["id"] for r in rs])
    for r in rs:
        r["group_ids"] = gids.get(r["id"], [])
    return rs


def get_watch_item(watch_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT * FROM watchlist WHERE id=%s", (int(watch_id),)))
        if not rs:
            return None
        gids = _watch_group_ids(conn, [rs[0]["id"]])
    rs[0]["group_ids"] = gids.get(rs[0]["id"], [])
    return rs[0]


def get_watch_by_code(code: str, market: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT * FROM watchlist WHERE code=%s AND market=%s",
                         (code, market)))
        if not rs:
            return None
        gids = _watch_group_ids(conn, [rs[0]["id"]])
    rs[0]["group_ids"] = gids.get(rs[0]["id"], [])
    return rs[0]


def _resolve_group_ids(conn, group_ids: Optional[List[int]]) -> List[int]:
    """校验分组 id 均存在；空/None → 默认组。返回去重后的合法 id 列表。"""
    if not group_ids:
        default = _rows(_exec(conn, "SELECT id FROM watch_groups WHERE is_default=1 LIMIT 1"))
        if not default:
            raise ValueError("默认分组缺失，请先初始化")
        return [default[0]["id"]]
    ids = sorted({int(g) for g in group_ids})
    ph = ",".join(["%s"] * len(ids))
    rs = _rows(_exec(conn, f"SELECT id FROM watch_groups WHERE id IN ({ph})", tuple(ids)))
    found = {r["id"] for r in rs}
    missing = [g for g in ids if g not in found]
    if missing:
        raise ValueError(f"分组不存在：{missing}")
    return ids


def add_watchlist(code: str, market: str, name: str = "",
                  group_ids: Optional[List[int]] = None,
                  note: Optional[str] = None) -> Dict[str, Any]:
    """幂等添加自选：已存在则合并 group_ids（D8），不重复建记录。

    note 只在首次添加或显式传入时写（不传不覆盖已有备注）。
    """
    code = (code or "").strip().upper()
    market = (market or "").strip().upper()
    if not code or not market:
        raise ValueError("code / market 不能为空")
    with get_conn() as conn:
        gids = _resolve_group_ids(conn, group_ids)
        rs = _rows(_exec(conn, "SELECT * FROM watchlist WHERE code=%s AND market=%s",
                         (code, market)))
        if rs:
            wid = rs[0]["id"]
            if note is not None:
                _exec(conn, "UPDATE watchlist SET note=%s WHERE id=%s",
                      (note[:255] or None, wid))
        else:
            mx = _rows(_exec(conn,
                "SELECT COALESCE(MAX(sort_order),0) AS m FROM watchlist"))[0]["m"]
            cur = _exec(conn, """INSERT INTO watchlist (code, market, name, note, sort_order)
                VALUES (%s,%s,%s,%s,%s)""",
                        (code, market, (name or "")[:64] or None,
                         (note or "")[:255] or None, int(mx) + 1))
            wid = int(cur.lastrowid)
        ph = ",".join(["(%s,%s)"] * len(gids))
        params: List[Any] = []
        for g in gids:
            params += [wid, g]
        _exec(conn, f"INSERT IGNORE INTO watchlist_groups (watch_id, group_id) VALUES {ph}",
              tuple(params))
    return get_watch_item(wid)


def delete_watchlist(watch_id: int) -> bool:
    """删除自选（watch_id FK 级联清空分组关联）。不存在返回 False。"""
    with get_conn() as conn:
        cur = _exec(conn, "DELETE FROM watchlist WHERE id=%s", (int(watch_id),))
        return bool(cur.rowcount)


def update_watchlist(watch_id: int, group_ids: Optional[List[int]] = None,
                     note: Optional[str] = None,
                     sort_order: Optional[int] = None) -> Dict[str, Any]:
    """PATCH：group_ids 为**全量替换**语义；替换后若为空 → 回落默认组（兜底）。"""
    row = get_watch_item(watch_id)
    if not row:
        raise ValueError(f"自选 {watch_id} 不存在")
    with get_conn() as conn:
        if note is not None:
            _exec(conn, "UPDATE watchlist SET note=%s WHERE id=%s",
                  (note[:255] or None, int(watch_id)))
        if sort_order is not None:
            _exec(conn, "UPDATE watchlist SET sort_order=%s WHERE id=%s",
                  (int(sort_order), int(watch_id)))
        if group_ids is not None:
            gids = _resolve_group_ids(conn, group_ids)   # 空列表 → 默认组
            _exec(conn, "DELETE FROM watchlist_groups WHERE watch_id=%s", (int(watch_id),))
            ph = ",".join(["(%s,%s)"] * len(gids))
            params: List[Any] = []
            for g in gids:
                params += [int(watch_id), g]
            _exec(conn,
                  f"INSERT IGNORE INTO watchlist_groups (watch_id, group_id) VALUES {ph}",
                  tuple(params))
    return get_watch_item(watch_id)


def batch_watchlist(action: str, ids: List[int],
                    group_id: Optional[int] = None) -> Dict[str, Any]:
    """批量操作：delete / add_to_group / remove_from_group。

    - delete：删自选本体（级联清关联）
    - add_to_group：幂等加入（已在组内忽略）
    - remove_from_group：只删该组关联；导致无组的标的回落默认组
    返回 {affected, fallback}。ids 里不存在的记录跳过（幂等语义）。
    """
    ids = sorted({int(i) for i in (ids or [])})
    if not ids:
        raise ValueError("ids 不能为空")
    if action not in ("delete", "add_to_group", "remove_from_group"):
        raise ValueError(f"未知批量操作：{action}")
    if action in ("add_to_group", "remove_from_group") and group_id is None:
        raise ValueError("该操作需要 group_id")
    affected = 0
    with get_conn() as conn:
        ph = ",".join(["%s"] * len(ids))
        if action in ("add_to_group", "remove_from_group"):
            g = _rows(_exec(conn, "SELECT * FROM watch_groups WHERE id=%s", (int(group_id),)))
            if not g:
                raise ValueError(f"分组 {group_id} 不存在")
            # 允许移出默认组（只要标的还有其他组）；无组兜底在下面统一处理
        if action == "delete":
            cur = _exec(conn, f"DELETE FROM watchlist WHERE id IN ({ph})", tuple(ids))
            affected = cur.rowcount or 0
        elif action == "add_to_group":
            rs = _rows(_exec(conn, f"SELECT id FROM watchlist WHERE id IN ({ph})", tuple(ids)))
            params = []
            for r in rs:
                params += [r["id"], int(group_id)]
            if params:
                ph2 = ",".join(["(%s,%s)"] * len(rs))
                cur = _exec(conn,
                    f"INSERT IGNORE INTO watchlist_groups (watch_id, group_id) VALUES {ph2}",
                    tuple(params))
                affected = cur.rowcount or 0
        else:  # remove_from_group
            cur = _exec(conn,
                f"DELETE FROM watchlist_groups WHERE group_id=%s AND watch_id IN ({ph})",
                (int(group_id),) + tuple(ids))
            affected = cur.rowcount or 0
        fallback = _fallback_orphan_watches(conn) if action == "remove_from_group" else 0
    return {"affected": affected, "fallback": fallback}


def watchlist_pairs() -> List[Tuple[str, str]]:
    """全部自选的 (market, code) 对（行情服务批量拉取用）。"""
    with get_conn() as conn:
        rs = _rows(_exec(conn, "SELECT market, code FROM watchlist ORDER BY id"))
    return [(r["market"], r["code"]) for r in rs]


def latest_predictions_map(pairs: List[Tuple[str, str]]) -> Dict[Tuple[str, str], Dict]:
    """取每只标的**最新一期**预测（方向/置信度/综合分），供自选池预测联动列。

    以 runs.generated_at 最新的期为准；不在当期预测池的标的无记录（前端显示 —）。
    """
    if not pairs:
        return {}
    with get_conn() as conn:
        latest = _rows(_exec(conn,
            "SELECT run_id FROM runs ORDER BY generated_at DESC LIMIT 1"))
        if not latest:
            return {}
        rid = latest[0]["run_id"]
        rs = _rows(_exec(conn, """
            SELECT code, market, direction, confidence, composite_score
              FROM predictions WHERE run_id=%s""", (rid,)))
    want = {(m.upper(), c.upper()) for m, c in pairs}
    out: Dict[Tuple[str, str], Dict] = {}
    for r in rs:
        key = ((r["market"] or "").upper(), (r["code"] or "").upper())
        if key in want:
            out[key] = {"run_id": rid, "direction": r["direction"],
                        "confidence": r["confidence"],
                        "composite_score": r["composite_score"]}
    return out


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


def seconds_since_last_task(task_names: List[str], within_sec: int) -> Dict[str, int]:
    """各任务最近一次启动距今多少秒（只取 within_sec 窗口内的）。

    手动重跑限流用它落库判定，**不能只靠进程内存**：gunicorn 配了
    `--max-requests 10`，worker 每十来个请求就重启一次，内存字典随之清零，
    「5 分钟限流」会被无声绕过（多 worker 部署时更是各算各的）。
    task_logs 已有 (task_name, started_at) 索引，这里走索引取每个名字的 MAX。
    """
    if not task_names:
        return {}
    ph = ",".join(["%s"] * len(task_names))
    sql = f"""SELECT task_name,
                     TIMESTAMPDIFF(SECOND, MAX(started_at), NOW()) AS age
                FROM task_logs
               WHERE task_name IN ({ph})
                 AND started_at IS NOT NULL
                 AND started_at >= NOW() - INTERVAL %s SECOND
               GROUP BY task_name"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, sql, tuple(task_names) + (int(within_sec),)))
    out: Dict[str, int] = {}
    for r in rows:
        age = r.get("age")
        if age is not None and 0 <= int(age) < int(within_sec):
            out[r["task_name"]] = int(age)
    return out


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
# 指标版本管理（indicator_versions，PRD §8.1）
# ============================================================
# 权威源在库：每次保存生成新版本（不可变快照），同 kind 下仅一条 is_active=1。
# 回滚 = 把旧版本重新置为生效（不复制内容，历史链完整）。
# config.load_rules() 优先读本表 active 版本，文件只作无库时的兜底。

IV_KINDS = ("technical", "rule")


def _iv_parse(row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        row["params"] = json.loads(row.get("params_json") or "{}")
    except (TypeError, ValueError):
        row["params"] = {}
    row["is_active"] = bool(row.get("is_active"))
    return row


def list_indicator_versions(kind: str = "", limit: int = 100) -> List[Dict[str, Any]]:
    """版本列表（新→旧）。kind 为空时返回两组全部。"""
    if kind and kind not in IV_KINDS:
        raise ValueError(f"未知指标类别：{kind}")
    sql = "SELECT * FROM indicator_versions"
    params: tuple = ()
    if kind:
        sql += " WHERE kind=%s"
        params = (kind,)
    sql += " ORDER BY id DESC LIMIT %s"
    with get_conn() as conn:
        rows = _rows(_exec(conn, sql, params + (min(max(int(limit), 1), 500),)))
    return [_iv_parse(r) for r in rows]


def get_indicator_version(version_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        rows = _rows(_exec(conn, "SELECT * FROM indicator_versions WHERE id=%s",
                           (int(version_id),)))
    return _iv_parse(rows[0]) if rows else None


def get_active_indicator(kind: str) -> Optional[Dict[str, Any]]:
    """当前生效版本。无记录返回 None（调用方回落默认值/文件）。"""
    if kind not in IV_KINDS:
        raise ValueError(f"未知指标类别：{kind}")
    with get_conn() as conn:
        rows = _rows(_exec(conn,
            "SELECT * FROM indicator_versions WHERE kind=%s AND is_active=1"
            " ORDER BY id DESC LIMIT 1", (kind,)))
    return _iv_parse(rows[0]) if rows else None


def create_indicator_version(kind: str, params: Dict[str, Any], note: str = "",
                             created_by: str = "system",
                             activate: bool = True) -> Dict[str, Any]:
    """保存新版本（params 必须已通过 indicator_params.validate_params）。

    版本号 `v{序号}` 按 kind 内已有版本数递增；UNIQUE(kind, version) 兜底防并发重号。
    activate=True 时同事务内把旧 active 清零、新版本置 1（原子切换）。
    """
    if kind not in IV_KINDS:
        raise ValueError(f"未知指标类别：{kind}")
    payload = json.dumps(params, ensure_ascii=False, sort_keys=True)
    with get_conn() as conn:
        n = _rows(_exec(conn,
            "SELECT COUNT(*) AS n FROM indicator_versions WHERE kind=%s",
            (kind,)))[0]["n"]
        version = f"v{int(n) + 1}"
        cur = _exec(conn, """
            INSERT INTO indicator_versions (kind, version, params_json, is_active, note, created_by)
            VALUES (%s,%s,%s,%s,%s,%s)""",
            (kind, version, payload, 1 if activate else 0,
             (note or "")[:255] or None, (created_by or "system")[:64]))
        vid = int(cur.lastrowid)
        if activate:
            _exec(conn, "UPDATE indicator_versions SET is_active=0"
                        " WHERE kind=%s AND id<>%s", (kind, vid))
        rows = _rows(_exec(conn, "SELECT * FROM indicator_versions WHERE id=%s", (vid,)))
    return _iv_parse(rows[0])


def activate_indicator_version(version_id: int) -> Dict[str, Any]:
    """激活指定版本（回滚入口）：同 kind 下其余版本全部置 0。版本不存在抛 ValueError。"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, "SELECT * FROM indicator_versions WHERE id=%s",
                           (int(version_id),)))
        if not rows:
            raise ValueError(f"指标版本 {version_id} 不存在")
        row = rows[0]
        _exec(conn, "UPDATE indicator_versions SET is_active=0 WHERE kind=%s",
              (row["kind"],))
        _exec(conn, "UPDATE indicator_versions SET is_active=1 WHERE id=%s",
              (int(version_id),))
    return get_indicator_version(version_id)


def ensure_indicator_seed() -> Dict[str, Any]:
    """首启播种：某 kind 无任何版本时，用当前生效参数建 v1。

    rule 组以 `config.load_rules()` 的文件值为种子（1.x 自定义阈值不丢）；
    technical 组用 DEFAULT_TECH。已有版本的 kind 不动（幂等）。
    """
    import indicator_params as IP
    seeded: Dict[str, Any] = {}
    for kind in IV_KINDS:
        if get_active_indicator(kind) is not None:
            continue
        if list_indicator_versions(kind, limit=1):
            # 有历史版本但没有 active（异常态）：激活最新一条，不新建
            latest = list_indicator_versions(kind, limit=1)[0]
            activate_indicator_version(latest["id"])
            seeded[kind] = latest["version"]
            continue
        if kind == "rule":
            params = C.load_rules()
        else:
            params = IP.defaults("technical")
        params, errs = IP.validate_params(kind, params)
        if errs:
            # 文件里可能有 1.x 遗留的非法值：回落默认并留痕，绝不把坏参数播进库
            log.warning("指标播种 %s 校验失败（回落默认值）: %s", kind, errs)
            params = IP.defaults(kind)
        row = create_indicator_version(kind, params, note="系统初始化播种",
                                       created_by="system", activate=True)
        seeded[kind] = row["version"]
    return seeded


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

    可复现关键（PRD §8.1.3）：`indicator_version_id` 记录绑定的 rule 版本，
    `indicator_snapshot_json` 冻结创建时刻的 technical+rule 完整参数——
    之后任何参数修改/回滚都不影响本任务重跑结果。
    """
    payload = json.dumps(cfg.get("params") or {}, ensure_ascii=False)
    universe = json.dumps(cfg.get("universe") or {}, ensure_ascii=False)
    snap = cfg.get("indicator_snapshot")
    snap_json = json.dumps(snap, ensure_ascii=False, sort_keys=True) if snap else None
    with get_conn() as conn:
        cur = _exec(conn, """
            INSERT INTO bt_runs (name, type, strategy, params_json, universe_json,
                                 indicator_version_id, indicator_snapshot_json,
                                 start_date, end_date, init_cash,
                                 commission, stamp_tax, slippage_bps, stop_loss_pct, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending')""", (
            cfg["name"], cfg["type"], cfg.get("strategy"), payload, universe,
            cfg.get("indicator_version_id"), snap_json,
            cfg.get("start_date") or None,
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
    """任务详情（含绩效指标 + 绑定指标版本号）。"""
    with get_conn() as conn:
        rs = _rows(_exec(conn, """
            SELECT r.*, m.total_return_pct, m.ann_return_pct, m.max_drawdown_pct,
                   m.sharpe, m.calmar, m.buy_hold_pct, m.excess_pct,
                   m.n_trades, m.n_open, m.win_rate_pct, m.profit_factor,
                   m.avg_win_pct, m.avg_loss_pct,
                   iv.version AS indicator_version
              FROM bt_runs r LEFT JOIN bt_metrics m ON m.run_id=r.id
              LEFT JOIN indicator_versions iv ON iv.id=r.indicator_version_id
             WHERE r.id=%s""", (run_id,)))
    if not rs:
        return None
    row = rs[0]
    try:
        row["indicator_snapshot"] = json.loads(row.get("indicator_snapshot_json") or "null")
    except (TypeError, ValueError):
        row["indicator_snapshot"] = None
    return row


def bt_data_range(run_id: int) -> Optional[Dict[str, Any]]:
    """回测**实际用到**的数据区间：净值曲线首末日 + 根数。

    **为什么从 `bt_equity` 反推而不是另存一列**：`run.start_date/end_date` 只是用户
    「请求」的区间，`get_klines()` 按它过滤时，库里没覆盖的日期会被静默丢弃
    （2026-12-11 实测：请求 2025-01-01 起，实际从 2025-11-26 开始，界面无任何提示）。
    净值曲线的首末日期就是真正参与计算的第一/最后一根 bar，从它反推不存在口径歧义，
    而且对**历史任务同样有效**（不需要 schema 迁移，也不用等重跑）。

    没有曲线（任务未成功 / 区间内无 K 线）返回 None，调用方必须如实提示"无法确认"。
    """
    with get_conn() as conn:
        rs = _rows(_exec(conn, """
            SELECT MIN(`date`) AS start, MAX(`date`) AS end, COUNT(*) AS bars
              FROM bt_equity WHERE run_id=%s""", (run_id,)))
    if not rs:
        return None
    r = rs[0]
    if not r.get("bars") or not r.get("start"):
        return None
    return {"start": str(r["start"]), "end": str(r["end"]), "bars": int(r["bars"])}


def bt_data_ranges(run_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """批量版 `bt_data_range`：对比页一次取多任务，避免 N+1 查询。"""
    ids = [int(x) for x in (run_ids or []) if x is not None]
    if not ids:
        return {}
    ph = ",".join(["%s"] * len(ids))
    with get_conn() as conn:
        rs = _rows(_exec(conn, f"""
            SELECT run_id, MIN(`date`) AS start, MAX(`date`) AS end, COUNT(*) AS bars
              FROM bt_equity WHERE run_id IN ({ph}) GROUP BY run_id""", tuple(ids)))
    out: Dict[int, Dict[str, Any]] = {}
    for r in rs:
        if not r.get("bars") or not r.get("start"):
            continue
        out[int(r["run_id"])] = {"start": str(r["start"]), "end": str(r["end"]),
                                 "bars": int(r["bars"])}
    return out


def bt_requested_codes() -> List[Dict[str, str]]:
    """回补目标集合：**predictions 覆盖到的标的** ∪ 历史热股池（`pool_items`）。

    P0-6 的回补不是为了"把库填满"，而是为了"让回测有样本、让 1.x 那批预测能结算"。
    所以顺序是：先保证被预测过的标的齐全（回测与结算都依赖它），再补热股池。
    返回去重后的 [{code, market}]，predictions 优先。
    """
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT code, market FROM predictions
             WHERE code IS NOT NULL AND market IS NOT NULL
             GROUP BY code, market
            UNION
            SELECT code, market FROM pool_items
             WHERE code IS NOT NULL AND market IS NOT NULL
             GROUP BY code, market"""))
    seen, out = set(), []
    for r in rows:
        key = (str(r["code"]), str(r["market"]).upper())
        if key in seen:
            continue
        seen.add(key)
        out.append({"code": key[0], "market": key[1]})
    return out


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
            SELECT r.*, m.total_return_pct, m.max_drawdown_pct, m.sharpe, m.win_rate_pct,
                   iv.version AS indicator_version
              FROM bt_runs r LEFT JOIN bt_metrics m ON m.run_id=r.id
              LEFT JOIN indicator_versions iv ON iv.id=r.indicator_version_id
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


def prune_bt_runs(keep: int) -> int:
    """回测保留策略（PRD §9.2）：只保留最近 keep 条**终态**任务，返回删除数。

    - pending/running 永不删（正在跑/排队的任务删了就是事故）
    - 终态按 finished_at（缺失回落 created_at）倒序保留，子表靠 CASCADE 清
    - worker 每次完成任务后调用；keep 来自系统配置 bt_keep_runs
    """
    keep = max(1, int(keep))
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT id FROM bt_runs
             WHERE status IN ('succeeded', 'failed')
             ORDER BY COALESCE(finished_at, created_at) DESC, id DESC
             LIMIT 18446744073709551615 OFFSET %s""", (keep,)))
        ids = [int(r["id"]) for r in rows]
        if not ids:
            return 0
        ph = ",".join(["%s"] * len(ids))
        cur = _exec(conn, f"DELETE FROM bt_runs WHERE id IN ({ph})", tuple(ids))
        return cur.rowcount or 0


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

    # 差异归因：逐字段比对（参数 + 区间 + 费率 + 指标版本）
    diff_keys = ["strategy", "start_date", "end_date", "init_cash",
                 "commission", "stamp_tax", "slippage_bps", "stop_loss_pct",
                 "indicator_version"]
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
            "win_rate_pct", "profit_factor", "duration_sec",
            "indicator_version_id", "indicator_version")} | {"params": r["params"]}
            for r in runs],
        "equity": {str(r["id"]): get_bt_equity(r["id"]) for r in runs},
        "diffs": diffs,
    }


# ============================================================
# 回测对比组（PRD §8.2.4，P1-1）
# ============================================================
# 表 `bt_compare_groups` 早在 2.0 schema 里建好，但一直没有 DAO、也没有接口 ——
# 于是"保存一组对比、下次一键复现"这件事在界面上根本不存在，用户每次都要手挑 id。
# 这里的口径：
# - 一组 2~5 个回测（与 compare 接口上限一致），**不做去重排序**：用户选的顺序
#   就是看图顺序，擅自排序会让曲线配色在下次打开时错位；
# - 名字唯一（DB 唯一键）——重名时必须给出可读提示，不能抛 500；
# - 存的 run_ids 允许指向后来被清掉的任务：读取时**如实标出失效项**，
#   不静默丢弃（丢一个 id 就会让用户以为"我当时选的只有 2 个"）。

BT_CG_MIN, BT_CG_MAX = 2, 5


def _cg_row(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        ids = json.loads(r.get("run_ids_json") or "[]")
    except (TypeError, ValueError):
        ids = []
    return {
        "id": int(r["id"]),
        "name": r.get("name"),
        "note": r.get("note"),
        "run_ids": [int(x) for x in ids if str(x).strip().lstrip("-").isdigit()],
        "created_at": str(r.get("created_at") or ""),
    }


def list_compare_groups() -> List[Dict[str, Any]]:
    """全部对比组（新→旧）。UI 的「我的对比组」用。"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT id, name, note, run_ids_json, created_at
              FROM bt_compare_groups ORDER BY created_at DESC, id DESC"""))
    return [_cg_row(r) for r in rows]


def get_compare_group(gid: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT id, name, note, run_ids_json, created_at
              FROM bt_compare_groups WHERE id=%s""", (gid,)))
    return _cg_row(rows[0]) if rows else None


def save_compare_group(name: str, run_ids: List[int], note: str = "") -> int:
    """新建对比组，返回 id。名字重复抛 `ValueError`（由调用方转 409/400）。

    `run_ids` 只校验"数量与格式"，**不校验任务是否还存在**：
    对比历史里本来就允许指向已被保留策略清掉的任务，读取时标失效即可；
    在这里拦反而会让"先存组、后清理"的正常流程报错。
    """
    nm = (name or "").strip()
    if not nm:
        raise ValueError("对比组名称不能为空")
    if len(nm) > 128:
        raise ValueError("对比组名称不能超过 128 字")
    ids: List[int] = []
    for x in run_ids or []:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            raise ValueError(f"run_ids 含非法项：{x!r}")
    if not (BT_CG_MIN <= len(ids) <= BT_CG_MAX):
        raise ValueError(f"对比组需要 {BT_CG_MIN}~{BT_CG_MAX} 个回测（收到 {len(ids)} 个）")
    try:
        with get_conn() as conn:
            cur = _exec(conn, """
                INSERT INTO bt_compare_groups (name, run_ids_json, note)
                VALUES (%s,%s,%s)""",
                        (nm, json.dumps(ids), (note or "").strip() or None))
            return int(cur.lastrowid)
    except pymysql.err.IntegrityError as e:
        if e.args and e.args[0] == 1062:
            raise ValueError(f"对比组「{nm}」已存在，换个名字或删掉旧的") from e
        raise


def update_compare_group(gid: int, name: str = None, run_ids: List[int] = None,
                         note: str = None) -> int:
    """改名 / 换成员。返回受影响行数（0 = 不存在）。重名同样抛 ValueError。"""
    sets, params = [], []
    if name is not None:
        nm = name.strip()
        if not nm:
            raise ValueError("对比组名称不能为空")
        sets.append("name=%s")
        params.append(nm[:128])
    if run_ids is not None:
        ids = [int(x) for x in run_ids]
        if not (BT_CG_MIN <= len(ids) <= BT_CG_MAX):
            raise ValueError(f"对比组需要 {BT_CG_MIN}~{BT_CG_MAX} 个回测（收到 {len(ids)} 个）")
        sets.append("run_ids_json=%s")
        params.append(json.dumps(ids))
    if note is not None:
        sets.append("note=%s")
        params.append(note.strip() or None)
    if not sets:
        return 0
    params.append(int(gid))
    try:
        with get_conn() as conn:
            cur = _exec(conn, f"UPDATE bt_compare_groups SET {', '.join(sets)} WHERE id=%s",
                        tuple(params))
            return cur.rowcount or 0
    except pymysql.err.IntegrityError as e:
        if e.args and e.args[0] == 1062:
            raise ValueError("对比组名称已存在，换一个") from e
        raise


def delete_compare_group(gid: int) -> int:
    with get_conn() as conn:
        cur = _exec(conn, "DELETE FROM bt_compare_groups WHERE id=%s", (int(gid),))
        return cur.rowcount or 0


def compare_group_runs(gid: int) -> Optional[Dict[str, Any]]:
    """展开一个对比组：返回 `{group, run_ids, missing, runs}`。

    `missing` 是"组里存了、但任务已被清掉"的 id —— 必须显式回给前端，
    否则用户会看到一个少了几条的对比而不知道为什么。
    """
    g = get_compare_group(gid)
    if not g:
        return None
    alive, missing = [], []
    for rid in g["run_ids"]:
        (alive if get_bt_run(rid) else missing).append(rid)
    return {"group": g, "run_ids": g["run_ids"], "missing": missing, "runs": alive}


def list_task_logs(task_name: str = "", limit: int = 50) -> List[Dict]:
    """任务执行记录（PRD §9.3 可观测性）。"""
    return recent_task_logs(task_name, limit)


# ============================================================
# LLM 调用记录与统计（PRD §9.1）
# ============================================================
# 口径说明（写死在这里，避免各处各算一套）：
# - 一次真实 HTTP 调用 = 一行；未配置/未启用**不记**，否则成功率被空跑稀释
# - ok   = HTTP 拿到内容（技术成功）
# - used = 结果被业务采用（业务成功）。ok=1 且 used=0 就是"通了但输出不合规"
# - 连通性测试 kind=connectivity_test 单独成组，默认不混进研判成功率

LLM_KIND_LABELS = {
    "market_narrative": "大盘研判",
    "stock_narratives": "个股观点",
    "connectivity_test": "连通性测试",
}


def log_llm_call(kind: str, model: str = "", ok: bool = False, used: bool = False,
                 duration_sec: Optional[float] = None,
                 http_status: Optional[int] = None, error: str = "") -> int:
    """记录一次 LLM 调用。error 截断 500 字，调用方须保证不含密钥。"""
    with get_conn() as conn:
        cur = _exec(conn, """
            INSERT INTO llm_calls (kind, model, ok, used, duration_sec,
                                   http_status, error, created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,NOW())
        """, (kind[:32], (model or "")[:64], 1 if ok else 0, 1 if used else 0,
              None if duration_sec is None else round(float(duration_sec), 3),
              http_status, (error or "")[:500] or None))
        return cur.lastrowid


def mark_llm_call_used(kind: str) -> None:
    """把该类型最近一条成功调用标为已采用（输出校验通过后才调）。"""
    with get_conn() as conn:
        _exec(conn, """
            UPDATE llm_calls SET used=1
             WHERE id = (SELECT id FROM (
                    SELECT id FROM llm_calls
                     WHERE kind=%s AND ok=1
                     ORDER BY created_at DESC, id DESC LIMIT 1) t)
        """, (kind,))


def llm_call_stats(days: int = 30) -> Dict[str, Any]:
    """LLM 调用统计：按 kind 分组的次数/成功率/采用率/平均耗时 + 最近调用。

    days<=0 表示全量。平均值只统计 duration_sec 非空的行（连接异常也有耗时，
    但历史脏数据可能为 NULL，不能当 0 拉低均值）。
    """
    days = int(days)
    where = ""
    params: List[Any] = []
    if days > 0:
        where = " WHERE created_at >= NOW() - INTERVAL %s DAY"
        params.append(days)
    with get_conn() as conn:
        rows = _rows(_exec(conn, f"""
            SELECT kind,
                   COUNT(*)                                   AS total,
                   SUM(ok=1)                                  AS ok_count,
                   SUM(used=1)                                AS used_count,
                   AVG(duration_sec)                          AS avg_sec,
                   MAX(duration_sec)                          AS max_sec,
                   MIN(duration_sec)                          AS min_sec,
                   MAX(created_at)                            AS last_at
              FROM llm_calls{where}
             GROUP BY kind
        """, tuple(params)))
        last_rows = _rows(_exec(conn, f"""
            SELECT kind, model, ok, used, duration_sec, http_status, error, created_at
              FROM llm_calls{where}
             ORDER BY created_at DESC, id DESC LIMIT 10
        """, tuple(params)))
        err_rows = _rows(_exec(conn, f"""
            SELECT error, COUNT(*) AS n FROM llm_calls
             {where + (" AND" if where else " WHERE")} ok=0 AND error IS NOT NULL
             GROUP BY error ORDER BY n DESC LIMIT 5
        """, tuple(params)))

    groups = []
    for r in rows:
        total = int(r["total"] or 0)
        okc = int(r["ok_count"] or 0)
        usedc = int(r["used_count"] or 0)
        avg = r["avg_sec"]
        groups.append({
            "kind": r["kind"],
            "label": LLM_KIND_LABELS.get(r["kind"], r["kind"]),
            "total": total,
            "ok_count": okc,
            "used_count": usedc,
            "fail_count": total - okc,
            "success_rate": round(okc * 100.0 / total, 1) if total else None,
            "used_rate": round(usedc * 100.0 / total, 1) if total else None,
            "avg_sec": None if avg is None else round(float(avg), 2),
            "max_sec": None if r["max_sec"] is None else round(float(r["max_sec"]), 2),
            "min_sec": None if r["min_sec"] is None else round(float(r["min_sec"]), 2),
            "last_at": r["last_at"],
        })
    groups.sort(key=lambda g: (-g["total"], g["kind"]))

    # 研判口径（排除连通性测试）——首页/设置页主看这个
    biz = [g for g in groups if g["kind"] != "connectivity_test"]
    bt = sum(g["total"] for g in biz)
    bo = sum(g["ok_count"] for g in biz)
    bu = sum(g["used_count"] for g in biz)
    with get_conn() as conn:
        agg = _rows(_exec(conn, f"""
            SELECT AVG(duration_sec) AS avg_sec, MAX(created_at) AS last_at
              FROM llm_calls
             {where + (" AND" if where else " WHERE")} kind <> 'connectivity_test'
        """, tuple(params)))[0]
    return {
        "days": days,
        "groups": groups,
        "recent": last_rows,
        "errors": [{"error": r["error"], "count": int(r["n"])} for r in err_rows],
        "business": {
            "total": bt,
            "ok_count": bo,
            "used_count": bu,
            "success_rate": round(bo * 100.0 / bt, 1) if bt else None,
            "used_rate": round(bu * 100.0 / bt, 1) if bt else None,
            "avg_sec": None if agg["avg_sec"] is None else round(float(agg["avg_sec"]), 2),
            "last_at": agg["last_at"],
        },
        "kind_labels": LLM_KIND_LABELS,
    }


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


# ============================================================
# 烟蒂股每日筛选（docs/需求-烟蒂股每日筛选.md）
# ============================================================

SCREEN_MARKETS = ("SH", "SZ", "BJ", "HK")


def list_screen_universe(markets: Tuple[str, ...] = SCREEN_MARKETS) -> List[Dict]:
    """筛选候选池：在市个股的代码/名称/行业/上市日/ST 标记。

    行业与上市年限都取自本地 `stock_master`（每日 08:00 全量同步），
    筛选任务不再打外网取这些静态字段。
    """
    if not markets:
        return []
    ph = ",".join(["%s"] * len(markets))
    with get_conn() as conn:
        return _rows(_exec(conn, f"""
            SELECT code, market, name, industry, list_date, is_st, status
              FROM stock_master
             WHERE market IN ({ph}) AND status='active'""", tuple(markets)))


def upsert_dividend_history(rows: List[Dict[str, Any]]) -> int:
    """写分红缓存。rows: [{code, market, year, ex_date, year_basis, dps, ...}]

    港股冷启动回填与每日增量共用；主键 (code, market, year, ex_date) 天然幂等。
    """
    if not rows:
        return 0
    params = [(
        r["code"], r["market"], int(r["year"]), r.get("ex_date") or "1970-01-01",
        r.get("year_basis") or "ex_date", r.get("dps"), r.get("dps_hkd"),
        r.get("currency"), (r.get("plan_text") or "")[:255],
        (r.get("progress") or "")[:32], r.get("source"), r.get("fetched_at"),
    ) for r in rows if r.get("code") and r.get("market") and r.get("year") is not None]
    if not params:
        return 0
    with get_conn() as conn:
        cur = conn.cursor()
        cur.executemany("""INSERT INTO dividend_history
            (code, market, `year`, ex_date, year_basis, dps, dps_hkd, currency,
             plan_text, progress, source, fetched_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                year_basis=VALUES(year_basis), dps=VALUES(dps), dps_hkd=VALUES(dps_hkd),
                currency=VALUES(currency), plan_text=VALUES(plan_text),
                progress=VALUES(progress), source=VALUES(source), fetched_at=VALUES(fetched_at)""",
            params)
    return len(params)


def dividend_year_map(markets: Tuple[str, ...], start_year: int) -> Dict[Tuple[str, str], Dict[int, float]]:
    """{(market, code): {year: 当年每股现金分红合计}}，只取 start_year 之后。"""
    if not markets:
        return {}
    ph = ",".join(["%s"] * len(markets))
    with get_conn() as conn:
        rows = _rows(_exec(conn, f"""
            SELECT code, market, `year`,
                   SUM(COALESCE(dps_hkd, dps, 0)) AS dps_sum
              FROM dividend_history
             WHERE market IN ({ph}) AND `year` >= %s
             GROUP BY code, market, `year`""", tuple(markets) + (int(start_year),)))
    out: Dict[Tuple[str, str], Dict[int, float]] = {}
    for r in rows:
        out.setdefault((r["market"], r["code"]), {})[int(r["year"])] = float(r["dps_sum"] or 0)
    return out


def dividend_ttm_map(markets: Tuple[str, ...], since_date: str) -> Dict[Tuple[str, str], float]:
    """{(market, code): 近 12 个月每股现金分红合计}（按除净日/除权日）。"""
    if not markets:
        return {}
    ph = ",".join(["%s"] * len(markets))
    with get_conn() as conn:
        rows = _rows(_exec(conn, f"""
            SELECT code, market, SUM(COALESCE(dps_hkd, dps, 0)) AS dps_sum
              FROM dividend_history
             WHERE market IN ({ph}) AND ex_date >= %s AND ex_date <> '1970-01-01'
             GROUP BY code, market""", tuple(markets) + (since_date,)))
    return {(r["market"], r["code"]): float(r["dps_sum"] or 0) for r in rows}


def dividend_special_flags(markets: Tuple[str, ...], since_date: str) -> Dict[Tuple[str, str], List[str]]:
    """近 12 个月方案文本里明写「特别」的分红记录（特别股息/特别分红）。"""
    if not markets:
        return {}
    ph = ",".join(["%s"] * len(markets))
    with get_conn() as conn:
        rows = _rows(_exec(conn, f"""
            SELECT code, market, plan_text
              FROM dividend_history
             WHERE market IN ({ph}) AND ex_date >= %s
               AND (plan_text LIKE '%%特别%%' OR plan_text LIKE '%%特别股息%%')""",
                           tuple(markets) + (since_date,)))
    out: Dict[Tuple[str, str], List[str]] = {}
    for r in rows:
        out.setdefault((r["market"], r["code"]), []).append(str(r.get("plan_text") or ""))
    return out


def dividend_cached_codes(market: str, start_year: int) -> Set[str]:
    """该市场已有分红缓存（含"查过但窗口内无分红"的 year=0 哨兵）的代码集合，供断点续跑。"""
    with get_conn() as conn:
        rows = _rows(_exec(conn, """
            SELECT DISTINCT code FROM dividend_history
             WHERE market=%s AND (`year` >= %s OR `year` = 0)""", (market, int(start_year))))
    return {r["code"] for r in rows}


def mark_dividend_scanned(codes: List[str], market: str, fetched_at: str) -> int:
    """给「查过但窗口内无现金分红」的个股留一条 year=0 的哨兵记录，避免每天重复拉。"""
    rows = [{"code": c, "market": market, "year": 0, "ex_date": "1970-01-01",
             "year_basis": "none", "dps": None, "source": "no_dividend",
             "fetched_at": fetched_at} for c in codes]
    return upsert_dividend_history(rows)


def save_value_screen_run(run: Dict[str, Any]) -> None:
    with get_conn() as conn:
        _exec(conn, """INSERT INTO value_screen_runs
            (run_id, trade_date, markets, params_json, stage_json, status, started_at)
            VALUES (%s,%s,%s,%s,%s,%s,NOW())
            ON DUPLICATE KEY UPDATE
                trade_date=VALUES(trade_date), markets=VALUES(markets),
                params_json=VALUES(params_json), status=VALUES(status)""",
              (run["run_id"], run["trade_date"], run.get("markets"),
               json.dumps(run.get("params") or {}, ensure_ascii=False),
               json.dumps(run.get("stage") or {}, ensure_ascii=False),
               run.get("status") or "running"))


def finish_value_screen_run(run_id: str, status: str,
                            stage: Optional[Dict] = None, error: str = "") -> None:
    with get_conn() as conn:
        _exec(conn, """UPDATE value_screen_runs
                SET status=%s, finished_at=NOW(), stage_json=%s, error=%s
              WHERE run_id=%s""",
              (status, json.dumps(stage or {}, ensure_ascii=False), (error or "")[:4000], run_id))


def replace_value_screen_items(run_id: str, trade_date: str, market: str,
                               items: List[Dict[str, Any]]) -> int:
    """覆盖式写榜单：先删该 (trade_date, 市场区) 旧数据再插，保证重跑幂等。

    `market` 传的是筛选大区（A / HK），而每行的 `market` 必须是交易所级
    （SH/SZ/BJ/HK）——明细接口按交易所查，写成 "A" 会对不上。
    """
    mkts = ("SH", "SZ", "BJ") if market.upper() == "A" else ("HK",)
    with get_conn() as conn:
        _exec(conn,
              f"DELETE FROM value_screen_items WHERE trade_date=%s AND market IN "
              f"({','.join(['%s'] * len(mkts))})", (trade_date,) + mkts)
        if not items:
            return 0
        params = [(
            run_id, trade_date, (it.get("market") or market).upper(), it["code"],
            it.get("name"), it.get("industry"),
            it.get("group_kind") or "normal", it.get("base_close"), it.get("turnover"),
            it.get("mcap"), it.get("dps_ttm"), it.get("yield_pct"), it.get("div_years"),
            it.get("div_year_basis"), it.get("gross_margin_pct"), it.get("roe_pct"),
            it.get("net_margin_pct"), it.get("gm_rank_pct"), it.get("nm_rank_pct"),
            it.get("score"), it.get("rank_no"), (it.get("note") or "")[:500],
        ) for it in items]
        cur = conn.cursor()
        cur.executemany("""INSERT INTO value_screen_items
            (run_id, trade_date, market, code, name, industry, group_kind, base_close,
             turnover, mcap, dps_ttm, yield_pct, div_years, div_year_basis,
             gross_margin_pct, roe_pct, net_margin_pct, gm_rank_pct, nm_rank_pct,
             score, rank_no, note)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                name=VALUES(name), industry=VALUES(industry), group_kind=VALUES(group_kind),
                base_close=VALUES(base_close), turnover=VALUES(turnover), mcap=VALUES(mcap),
                dps_ttm=VALUES(dps_ttm), yield_pct=VALUES(yield_pct),
                div_years=VALUES(div_years), div_year_basis=VALUES(div_year_basis),
                gross_margin_pct=VALUES(gross_margin_pct), roe_pct=VALUES(roe_pct),
                net_margin_pct=VALUES(net_margin_pct), gm_rank_pct=VALUES(gm_rank_pct),
                nm_rank_pct=VALUES(nm_rank_pct), score=VALUES(score),
                rank_no=VALUES(rank_no), note=VALUES(note)""", params)
    return len(params)


def list_value_screen_runs(limit: int = 30) -> List[Dict]:
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT run_id, trade_date, markets, status, started_at, finished_at, error
              FROM value_screen_runs ORDER BY trade_date DESC, run_id DESC LIMIT %s""",
                           (int(limit),)))


def get_value_screen_run(run_id: str) -> Optional[Dict]:
    with get_conn() as conn:
        rows = _rows(_exec(conn, "SELECT * FROM value_screen_runs WHERE run_id=%s", (run_id,)))
    if not rows:
        return None
    r = rows[0]
    for k in ("params_json", "stage_json"):
        try:
            r[k.replace("_json", "")] = json.loads(r.get(k) or "{}")
        except (ValueError, TypeError):
            r[k.replace("_json", "")] = {}
    return r


def latest_value_screen_run(market: str = "") -> Optional[Dict]:
    """最近一期成功运行（可按市场过滤：markets 字段形如 'A,HK'）。"""
    sql = "SELECT run_id FROM value_screen_runs WHERE status='succeeded'"
    params: List[Any] = []
    if market:
        sql += " AND markets LIKE %s"
        params.append(f"%{market.upper()}%")
    sql += " ORDER BY trade_date DESC, run_id DESC LIMIT 1"
    with get_conn() as conn:
        rows = _rows(_exec(conn, sql, tuple(params)))
    return get_value_screen_run(rows[0]["run_id"]) if rows else None


def _vsi_clause(run_id: str = "", trade_date: str = "", market: str = "",
                group_kind: str = "") -> Tuple[str, List[Any]]:
    conds, params = [], []
    if run_id:
        conds.append("run_id=%s"); params.append(run_id)
    if trade_date:
        conds.append("trade_date=%s"); params.append(trade_date)
    if market:
        if market.upper() == "A":      # 榜单按 A/HK 两大区展示，A 展开为三个交易所
            conds.append("market IN ('SH','SZ','BJ')")
        else:
            conds.append("market=%s"); params.append(market.upper())
    if group_kind:
        conds.append("group_kind=%s"); params.append(group_kind)
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    return where, params


_VSI_SORTABLE = {
    "rank_no", "market", "code", "name", "industry", "group_kind", "base_close",
    "yield_pct", "dps_ttm", "div_years", "gross_margin_pct", "roe_pct",
    "net_margin_pct", "gm_rank_pct", "nm_rank_pct", "score", "turnover", "mcap",
}


def list_value_screen_items(run_id: str = "", trade_date: str = "", market: str = "",
                            group_kind: str = "", limit: int = 500,
                            offset: int = 0, sort_by: str = "",
                            sort_dir: str = "") -> List[Dict]:
    where, params = _vsi_clause(run_id, trade_date, market, group_kind)
    if sort_by in _VSI_SORTABLE and sort_dir in ("asc", "desc"):
        # 空值统一排最后：MySQL 的 NULL 在 ASC 时排最前，用 IS NULL 先分组
        dir_sql = "ASC" if sort_dir == "asc" else "DESC"
        order = f"({sort_by} IS NULL), {sort_by} {dir_sql}, market, group_kind, rank_no"
    else:
        order = "market, group_kind, rank_no"
    with get_conn() as conn:
        return _rows(_exec(conn, f"""
            SELECT * FROM value_screen_items{where}
             ORDER BY {order} LIMIT %s OFFSET %s""",
                           tuple(params) + (int(limit), int(offset))))


def count_value_screen_items(run_id: str = "", trade_date: str = "", market: str = "",
                             group_kind: str = "") -> int:
    where, params = _vsi_clause(run_id, trade_date, market, group_kind)
    with get_conn() as conn:
        rows = _rows(_exec(conn, f"SELECT COUNT(*) n FROM value_screen_items{where}",
                           tuple(params)))
    return int(rows[0]["n"]) if rows else 0


def get_value_screen_item(run_id: str, market: str, code: str) -> Optional[Dict]:
    with get_conn() as conn:
        rows = _rows(_exec(conn, """SELECT * FROM value_screen_items
            WHERE run_id=%s AND market=%s AND code=%s""", (run_id, market, code)))
    return rows[0] if rows else None


def dividend_history_of(code: str, market: str, limit: int = 40) -> List[Dict]:
    """单只分红年表（命中理由抽屉用）。"""
    with get_conn() as conn:
        return _rows(_exec(conn, """
            SELECT `year`, year_basis, ex_date, dps, dps_hkd, currency, plan_text, progress, source
              FROM dividend_history
             WHERE code=%s AND market=%s AND `year` > 0
             ORDER BY `year` DESC, ex_date DESC LIMIT %s""", (code, market, int(limit))))
