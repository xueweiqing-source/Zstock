"""消息栏服务（首页三栏之一，PRD §5.2）

职责：拉取 → 归一化 → 去重 → 排序取 TOP10 → 落库 → 对外快照。

数据源（都走 provider 抽象，含熔断/限流/源级隔离）：
- 国内：东方财富 7x24 快讯 `S.fetch_news()`（已验证可用）
- 国外：Google News / CNBC / Investing / BBC / FT 五源 RSS `S.fetch_foreign_news()`
  实测 2026-12：Reuters 已 404（已从源列表移除）；单源抖动只降级该源。

**刷新模型（与 PRD §1.4「三区块互不阻塞」对齐）**
- `GET /api/news` 只读库，**永不阻塞**：库里有数据立即返回；数据过期（> 5min）
  时顺手抛一个后台线程去刷，本次结果照常返回并标 `is_stale=true`。
- `POST /api/news/refresh` 同步拉一次（用户显式要求），限流 1 次/分钟。
- 可选常驻 5min 定时线程：`SF_NEWS_SCHEDULER=1` 时由 `create_app()` 启动
  （gunicorn `-w 1` 单进程；多 worker 会各起一份，靠 title_hash 唯一索引兜底不重复）。
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import config as C
import db as D
from services import providers as S
from services import session as SS

log = logging.getLogger("services.news")

# 拉取间隔/保留天数改为系统配置驱动（PRD §9.2，Web 可改即时生效）。
# 保留常量名作默认值参考；运行时一律走 _interval()/_keep_days() 现读配置。
REFETCH_SECONDS = 300          # 默认 5 分钟（实际取 system.news_interval_sec）
MANUAL_MIN_INTERVAL = 60       # 手动刷新限流 1 次/分钟（PRD §5.2.4）
TOP_N = 10                     # 每栏 TOP10
KEEP_DAYS = 7                  # 默认 7 天（实际取 system.news_keep_days）
DOMESTIC_HOURS = 24            # 国内快讯回溯窗口
FOREIGN_PER_SOURCE = 8
FOREIGN_TOTAL = 60             # 多抓一些再统一排序取 TOP10

def _interval() -> int:
    """新闻拉取间隔（秒），现读系统配置（PRD §9.2），保存后下一轮即生效。"""
    return int(C.load_system_config()["news_interval_sec"])


def _keep_days() -> int:
    """新闻落库保留天数，现读系统配置。"""
    return int(C.load_system_config()["news_keep_days"])


# 对外 region 参数 → 库内 region 值
REGIONS = {"cn": "domestic", "intl": "foreign"}
REGION_LABELS = {"domestic": "国内", "foreign": "国外"}

# 同事件多源时保留来源权重最高者（PRD §5.2.3）
SOURCE_WEIGHT = {
    C.SRC_EM_NEWS: 5,        # 东方财富 7x24 快讯
    C.SRC_CNBC: 3,
    C.SRC_GOOGLE_NEWS: 3,
    C.SRC_BBC: 2,
    C.SRC_FT: 2,
    C.SRC_INVESTING: 1,
}

_LOCK = threading.Lock()
_COLLECTING = False
_LAST_COLLECT = 0.0
_LAST_MANUAL = 0.0
_LAST_REPORT: Dict[str, Any] = {}
_SCHEDULER_STARTED = False

_TZ_BJ = ZoneInfo(SS.BJ_TZ)
_PUNCT_RE = re.compile(r"[\s\u3000!-/:-@\[-`{-~，。！？；：、“”‘’（）《》【】—…·]+")


# ============================================================
# 归一化
# ============================================================

def norm_title(title: str) -> str:
    """标题归一化：去标点/空白/大小写（PRD §5.2.3）"""
    return _PUNCT_RE.sub("", (title or "").lower())


def title_hash(title: str) -> str:
    """归一化标题的 SHA256 —— 同事件不同来源会得到同一个值"""
    return hashlib.sha256(norm_title(title).encode("utf-8")).hexdigest()


def parse_time(raw: str) -> Optional[datetime]:
    """把两种源的时间格式统一成**北京时间 naive datetime**。

    - 东财：`2026-12-08 14:30:00`（已是北京时间）
    - RSS：`Mon, 07 Dec 2026 20:42:19 GMT`（UTC，需换算）
    解析不出来返回 None —— 排序时排最后，绝不编造时间。
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(_TZ_BJ).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _normalize(raw: Dict[str, Any], region: str) -> Optional[Dict[str, Any]]:
    title = (raw.get("title") or "").strip()
    if not title:
        return None
    dt = parse_time(raw.get("time") or "")
    return {
        "title": title[:500],
        "summary": (raw.get("summary") or "")[:1000],
        "url": (raw.get("url") or "").strip()[:500],
        "source": raw.get("source") or "",
        "region": region,
        "news_time": dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "",
        "_dt": dt,
    }


def _dedupe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同 title_hash 只留来源权重最高者；权重相同留更早发布的那条。

    （PRD §5.2.3：去重后同 hash 只留最早来源。这里按"权重优先、同权重取早"，
    既满足保留权威源，又不让聚合站的低质稿顶掉原始报道。）
    """
    best: Dict[str, Dict[str, Any]] = {}
    for it in items:
        h = title_hash(it["title"])
        cur = best.get(h)
        if cur is None:
            best[h] = it
            continue
        w_new = SOURCE_WEIGHT.get(it["source"], 1)
        w_cur = SOURCE_WEIGHT.get(cur["source"], 1)
        if w_new > w_cur:
            best[h] = it
        elif w_new == w_cur and (it["_dt"] and cur["_dt"] and it["_dt"] > cur["_dt"]):
            best[h] = it
    return list(best.values())


def _top(items: List[Dict[str, Any]], n: int = TOP_N) -> List[Dict[str, Any]]:
    """按发布时间倒序取前 n 条；无时间的排最后（不丢，但不占榜）"""
    items = sorted(
        items,
        key=lambda x: (x["_dt"] or datetime.min, x.get("source", "")),
        reverse=True,
    )
    return items[:n]


# ============================================================
# 采集与落库
# ============================================================

def _fetch_domestic() -> Dict[str, Any]:
    try:
        rows = S.fetch_news(hours_back=DOMESTIC_HOURS, page_size=100)
        return {"rows": rows or [], "failed": []}
    except Exception as e:  # noqa: BLE001
        log.warning("国内新闻拉取失败: %s", e)
        return {"rows": [], "failed": ["东方财富7x24快讯"]}


def _fetch_foreign() -> Dict[str, Any]:
    try:
        res = S.fetch_foreign_news(per_source=FOREIGN_PER_SOURCE, total=FOREIGN_TOTAL)
        return {"rows": res.get("items") or [], "failed": res.get("failed_sources") or []}
    except Exception as e:  # noqa: BLE001
        log.warning("国外新闻拉取失败: %s", e)
        return {"rows": [], "failed": ["国外 RSS 全部源"]}


def collect(force: bool = False) -> Dict[str, Any]:
    """拉一次两栏新闻并落库。返回本次采集摘要；并发调用只跑一份。"""
    global _COLLECTING, _LAST_COLLECT, _LAST_REPORT

    with _LOCK:
        if _COLLECTING:
            return dict(_LAST_REPORT) | {"skipped": "already_collecting"}
        if not force and time.time() - _LAST_COLLECT < _interval() and _LAST_REPORT:
            return dict(_LAST_REPORT) | {"skipped": "fresh"}
        _COLLECTING = True
    try:
        started = C.now_bj()
        batch_id = D.BAR_RUN_PREFIX + started.strftime("%Y%m%d_%H%M")
        dom = _fetch_domestic()
        frn = _fetch_foreign()

        report: Dict[str, Any] = {
            "fetched_at": started.strftime("%Y-%m-%d %H:%M:%S"),
            "run_id": batch_id,
            "regions": {},
            "failed_sources": [],
        }
        saved = 0
        for region, packed in (("domestic", dom), ("foreign", frn)):
            raw_items = [_normalize(r, region) for r in packed["rows"]]
            items = _top(_dedupe([i for i in raw_items if i]))

            # 落库：rank 取当前榜单名次；fetched_at 取本批时间
            rows = []
            for i, it in enumerate(items, 1):
                it = dict(it)
                it.update({
                    "run_id": batch_id,
                    "rank": i,
                    "fetched_at": started.strftime("%Y-%m-%d %H:%M:%S"),
                    "hash": D.news_hash(it["title"], it["url"]),
                    "title_hash": title_hash(it["title"]),
                })
                it.pop("_dt", None)
                rows.append(it)
            try:
                saved += D.upsert_bar_news(rows)
            except Exception as e:  # noqa: BLE001  DB 故障不能吞掉本次结果
                log.warning("消息栏落库失败: %s", e)

            report["regions"][region] = {
                "count": len(items),
                "fetched": len(packed["rows"]),
                "failed_sources": packed["failed"],
            }
            report["failed_sources"].extend(packed["failed"])

        try:
            D.cleanup_bar_news(_keep_days())
        except Exception as e:  # noqa: BLE001
            log.debug("消息栏清理跳过: %s", e)

        report["saved"] = saved
        with _LOCK:
            _LAST_COLLECT = time.time()
            _LAST_REPORT = report
        log.info("消息栏拉取完成 %s：国内 %d / 国外 %d（失败源 %s）",
                 batch_id,
                 report["regions"]["domestic"]["count"],
                 report["regions"]["foreign"]["count"],
                 ",".join(report["failed_sources"]) or "无")
        return report
    finally:
        with _LOCK:
            _COLLECTING = False


def _spawn_collect(force: bool = False) -> None:
    """后台线程刷一次（不阻塞请求）"""
    t = threading.Thread(target=lambda: _safe_collect(force), daemon=True,
                         name="news-collect")
    t.start()


def _safe_collect(force: bool = False) -> None:
    try:
        collect(force=force)
    except Exception as e:  # noqa: BLE001
        log.warning("消息栏后台拉取异常: %s", e)


# ============================================================
# 对外快照
# ============================================================

def _age_seconds(last_fetch: Optional[str]) -> Optional[float]:
    if not last_fetch:
        return None
    try:
        dt = datetime.strptime(last_fetch, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None
    return (C.now_bj() - dt).total_seconds()


def _fmt_ts(v: Any) -> Optional[str]:
    """把 DB 取出的时间统一成 `%Y-%m-%d %H:%M:%S` 字符串。

    MySQL DATETIME 经 pymysql 取出来是 `datetime` 对象，Flask 的默认 JSON 编码器
    会把它序列化成 RFC 1123（`Tue, 08 Dec 2026 15:49:16 GMT`）——明明是北京时间
    却带了个 GMT 后缀，前端显示错、和别的接口口径也不一致。出口处统一转。
    """
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)


def snapshot(region_key: str = "cn", limit: int = TOP_N,
             refresh_async: bool = True) -> Dict[str, Any]:
    """消息栏快照。只读库（毫秒级），过期时顺手抛后台刷新，**永不阻塞**。"""
    region = REGIONS.get((region_key or "cn").strip().lower())
    if not region:
        raise ValueError(f"region 需为 {'/'.join(REGIONS)}")

    items: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    db_err: Optional[str] = None
    try:
        items = D.list_bar_news(region, limit=limit)
        meta = D.bar_news_meta()
    except Exception as e:  # noqa: BLE001  DB 挂了也要给前端一个能解释的响应
        db_err = str(e)
        log.warning("消息栏查询失败: %s", e)

    last_fetch = meta.get("last_fetch")
    age = _age_seconds(last_fetch)
    empty = not items
    is_stale = empty or age is None or age > _interval()

    if refresh_async and is_stale:
        _spawn_collect()

    next_fetch_at = None
    if last_fetch and age is not None:
        nxt = datetime.strptime(last_fetch, "%Y-%m-%d %H:%M:%S") + timedelta(
            seconds=_interval())
        next_fetch_at = nxt.strftime("%Y-%m-%d %H:%M:%S")

    return {
        "region": region,
        "region_key": region_key,
        "label": REGION_LABELS[region],
        "items": [
            {
                "title": it.get("title"),
                "url": it.get("url"),
                "source": it.get("source"),
                "published_at": _fmt_ts(it.get("news_time")),
                "fetched_at": _fmt_ts(it.get("fetched_at")),
                "rank": it.get("rank"),
            }
            for it in items
        ],
        "fetched_at": _fmt_ts(last_fetch),
        "next_fetch_at": next_fetch_at,
        "is_stale": is_stale,
        "refetch_seconds": _interval(),
        "db_error": db_err,
    }


def manual_refresh() -> Dict[str, Any]:
    """手动刷新（PRD §5.2.4：限流 1 次/分钟）"""
    global _LAST_MANUAL
    with _LOCK:
        gap = time.time() - _LAST_MANUAL
        if gap < MANUAL_MIN_INTERVAL:
            return {
                "ok": False,
                "throttled": True,
                "retry_after": int(MANUAL_MIN_INTERVAL - gap) or 1,
                "message": f"刷新过于频繁，请 {int(MANUAL_MIN_INTERVAL - gap) or 1} 秒后再试",
            }
        _LAST_MANUAL = time.time()

    report = collect(force=True)
    if report.get("skipped") == "already_collecting":
        return {"ok": False, "message": "上一批还在拉取中，请稍候"}
    return {
        "ok": True,
        "fetched_at": report.get("fetched_at"),
        "regions": report.get("regions"),
        "failed_sources": report.get("failed_sources") or [],
        "message": "已刷新",
    }


# ============================================================
# 可选常驻定时线程
# ============================================================

def start_scheduler() -> bool:
    """启动 5 分钟常驻拉取线程（`SF_NEWS_SCHEDULER=1` 时由应用工厂调用）"""
    global _SCHEDULER_STARTED
    with _LOCK:
        if _SCHEDULER_STARTED:
            return False
        _SCHEDULER_STARTED = True

    def _loop() -> None:
        log.info("消息栏定时拉取线程已启动（间隔取系统配置，当前 %ds）", _interval())
        while True:
            _safe_collect()
            time.sleep(_interval())

    threading.Thread(target=_loop, daemon=True, name="news-scheduler").start()
    return True
