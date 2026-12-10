"""数据源基础设施：HTTP 客户端 / 熔断 / TTL 缓存 / singleflight / 降级

拆自原 scrapers.py 的 `_get` / `_post_json`，并补上 PRD §11.2.3 坑 10 与
§5.1 / §6.1.3 要求的三项能力：

1. **按 host 熔断**——东财 push2 是 IP 级限流，触发后整个域名被掐断
   （`RemoteDisconnected`，0.1s 内快速断开）。1.x 的 `HTTP_RETRIES=3` + 线性
   backoff 只会把封禁时间拉长，所以连续失败达阈值后必须**短路不再请求**。
2. **TTL 缓存 + singleflight**——前端 5s 轮询不得叠加外网调用；同一 key
   并发只发一次请求，其余等待结果。
3. **降级链**——主源失败时按顺序尝试备源，缺口如实标注不估算。

线程安全：gunicorn 用 `--threads 4`，熔断器与缓存均加锁。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests

import config as C

log = logging.getLogger("providers")


def now_iso() -> str:
    """统一时间戳（北京时间）。

    全站展示与落库都以北京时间为准，不能依赖容器本地时区（默认 UTC，会差 8 小时）。
    """
    return C.now_bj().strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# 熔断器（按 host 维度）
# ============================================================

class CircuitBreaker:
    """三态熔断：closed（正常）→ open（短路）→ half_open（试探）

    - closed：放行，统计连续失败；达阈值转 open
    - open：直接短路（不发请求、不重试），冷却期满转 half_open
    - half_open：放行有限次试探，成功即回 closed，失败立即回 open
    """

    def __init__(self, fail_threshold: int, cooldown: float, half_open_max: int):
        self.fail_threshold = fail_threshold
        self.cooldown = cooldown
        self.half_open_max = half_open_max
        self._lock = threading.Lock()
        self._fails: Dict[str, int] = {}
        self._opened_at: Dict[str, float] = {}
        self._half_open_used: Dict[str, int] = {}

    def allow(self, host: str) -> Tuple[bool, str]:
        """是否放行。返回 (allowed, reason)"""
        with self._lock:
            opened = self._opened_at.get(host)
            if opened is None:
                return True, "closed"
            elapsed = time.time() - opened
            if elapsed < self.cooldown:
                return False, f"open(冷却剩余 {self.cooldown - elapsed:.0f}s)"
            # 冷却期满 → half_open
            used = self._half_open_used.get(host, 0)
            if used >= self.half_open_max:
                # 试探名额用完，重新计时
                self._opened_at[host] = time.time()
                self._half_open_used[host] = 0
                return False, "open(试探名额用尽，重新冷却)"
            self._half_open_used[host] = used + 1
            return True, "half_open"

    def record_success(self, host: str) -> None:
        with self._lock:
            self._fails.pop(host, None)
            self._opened_at.pop(host, None)
            self._half_open_used.pop(host, None)

    def record_failure(self, host: str) -> None:
        with self._lock:
            if host in self._opened_at:
                # half_open 试探失败 → 立即重新打开
                self._opened_at[host] = time.time()
                self._half_open_used[host] = 0
                return
            n = self._fails.get(host, 0) + 1
            self._fails[host] = n
            if n >= self.fail_threshold:
                self._opened_at[host] = time.time()
                self._half_open_used[host] = 0
                log.warning("熔断打开 %s（连续失败 %d 次，冷却 %ds）",
                            host, n, self.cooldown)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "open_hosts": {
                    h: round(self.cooldown - (time.time() - t), 1)
                    for h, t in self._opened_at.items()
                },
                "fail_counts": dict(self._fails),
            }


breaker = CircuitBreaker(
    fail_threshold=C.CB_FAIL_THRESHOLD,
    cooldown=C.CB_COOLDOWN_SECONDS,
    half_open_max=C.CB_HALF_OPEN_MAX,
)


# ============================================================
# HTTP 客户端
# ============================================================

class HttpClient:
    """带限速、重试、熔断的 HTTP 客户端

    返回值约定（与 1.x `_get` 一致，调用方无需改判断逻辑）：
    - JSON 响应 → dict / list
    - 文本响应 → str（GBK 响应已解码）
    - 失败 → None
    """

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": C.USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        self._rate_lock = threading.Lock()
        self._last_req = 0.0

    def _throttle(self) -> None:
        """礼貌限速：保证任意两次请求间隔 >= REQUEST_INTERVAL"""
        with self._rate_lock:
            gap = C.REQUEST_INTERVAL - (time.time() - self._last_req)
            if gap > 0:
                time.sleep(gap)
            self._last_req = time.time()

    def request(self, method: str, url: str, **kwargs) -> Any:
        host = urlparse(url).netloc or "unknown"
        allowed, reason = breaker.allow(host)
        if not allowed:
            log.debug("熔断短路 %s %s", host, reason)
            return None

        last_err = None
        for i in range(C.HTTP_RETRIES):
            try:
                self._throttle()
                resp = self.session.request(method, url, timeout=C.HTTP_TIMEOUT, **kwargs)
                resp.raise_for_status()
                breaker.record_success(host)
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype or resp.text[:1] in "{[":
                    return resp.json()
                # 腾讯行情是 GBK；requests 的 apparent_encoding 可能猜错
                if resp.encoding and resp.encoding.lower() in ("gbk", "gb2312", "gb18030"):
                    return resp.content.decode("gbk", errors="replace")
                return resp.text
            except requests.HTTPError as e:
                # 业务性失败 vs 传输性失败，必须分开算：
                #   501/404/410/400 = 这个标的/这组参数不被数据源支持（确定性响应）。
                #   腾讯 fqkline 对少数代码（如 sh600410 / sz000158）恒回 501，
                #   若按传输失败计入熔断，**连续 5 个异常标的就能把整个 host 切断 120s**，
                #   后续几百只标的的 K 线全部被短路（2026-12-08 实测：132 只里有 100+
                #   拿不到 K 线，且大盘预测的指数趋势因子整块消失）。
                # 这类失败只影响该 URL，不影响数据源可用性 → 不重试、不计熔断。
                code = getattr(getattr(e, "response", None), "status_code", 0) or 0
                if code in (400, 404, 410, 501):
                    log.debug("%s 业务失败(%s) 不重试/不计熔断: %s", method, code, url)
                    return None
                last_err = e
                if not breaker.allow(host)[0]:
                    log.warning("重试中止（熔断已开）%s: %s", url, last_err)
                    return None
                if i < C.HTTP_RETRIES - 1:
                    time.sleep(C.HTTP_BACKOFF * (i + 1))
            except Exception as e:  # noqa: BLE001
                last_err = e
                # 重试内不计数（否则 阈值/重试次数 个请求就误熔断），
                # 但若熔断已打开则立即中止，不再放大限流
                if not breaker.allow(host)[0]:
                    log.warning("重试中止（熔断已开）%s: %s", url, last_err)
                    return None
                if i < C.HTTP_RETRIES - 1:
                    time.sleep(C.HTTP_BACKOFF * (i + 1))

        # 整个请求最终失败 → 记 1 次失败（达阈值即熔断）
        breaker.record_failure(host)
        log.warning("%s 失败 %s: %s", method, url, last_err)
        return None

    def get(self, url: str, **kwargs) -> Any:
        return self.request("GET", url, **kwargs)

    def post_json(self, url: str, payload: dict, **kwargs) -> Any:
        return self.request("POST", url, json=payload, **kwargs)


http = HttpClient()


# ============================================================
# TTL 缓存 + singleflight
# ============================================================

class TtlCache:
    """TTL 缓存 + singleflight 单飞

    singleflight：同一 key 并发时只执行一次 producer，其余线程等待同一结果，
    避免 5s 轮询 × 多标签页把外网接口打爆（PRD §6.1.3）。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._val: Dict[str, Tuple[float, Any]] = {}
        self._inflight: Dict[str, threading.Event] = {}

    def get(self, key: str, ttl: float, producer: Callable[[], Any],
            stale_ok: bool = True) -> Tuple[Any, bool]:
        """返回 (value, is_stale)

        - 缓存未过期 → 直接返回，is_stale=False
        - 缓存过期 → singleflight 刷新；刷新失败且 stale_ok → 返回旧值，is_stale=True
        - 无缓存且刷新失败 → (None, True)
        """
        now = time.time()
        with self._lock:
            hit = self._val.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1], False
            ev = self._inflight.get(key)
            if ev is None:
                ev = threading.Event()
                self._inflight[key] = ev
                leader = True
            else:
                leader = False

        if not leader:
            # 跟随者：等 leader 完成
            ev.wait(timeout=C.HTTP_TIMEOUT * C.HTTP_RETRIES + 5)
            with self._lock:
                hit = self._val.get(key)
                if hit:
                    return hit[1], False
            return None, True

        try:
            val = producer()
        except Exception as e:  # noqa: BLE001
            log.warning("缓存刷新异常 %s: %s", key, e)
            val = None
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            ev.set()

        with self._lock:
            if val is not None:
                self._val[key] = (time.time(), val)
                return val, False
            # 刷新失败：降级返回旧值
            if stale_ok and hit:
                return hit[1], True
        return None, True

    def clear(self) -> None:
        with self._lock:
            self._val.clear()

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {"keys": len(self._val), "inflight": len(self._inflight)}


cache = TtlCache()


# ============================================================
# 降级链
# ============================================================

def first_ok(*fns: Callable[[], Any], non_empty: Optional[Callable[[Any], bool]] = None) -> Tuple[Any, str]:
    """依次尝试多个数据源，返回第一个有效结果 (value, source_label)

    non_empty：判定"有效"的函数，默认 `v is not None`。
    全部失败返回 (None, "none")。缺口如实返回，不估算。
    """
    check = non_empty or (lambda v: v is not None)
    for i, fn in enumerate(fns):
        try:
            v = fn()
        except Exception as e:  # noqa: BLE001
            log.warning("降级链第 %d 项异常: %s", i, e)
            continue
        if check(v):
            return v, getattr(fn, "__name__", f"fn{i}")
    return None, "none"


# ============================================================
# 数据源开关（PRD §9.2：单源故障时手动摘除）
# ============================================================

def source_gate(name: str, empty: Any):
    """装饰器：源被手动摘除时短路返回 empty，不发外网请求。

    摘除 ≠ 故障：不重试、不计熔断，直接走调用方既有降级链
    （备源 / 缓存 stale / 如实标缺口）。每次调用现读配置，
    Web 保存后下一次请求即生效，无需重启。
    """
    def deco(fn):
        import functools

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            if not C.source_enabled(name):
                log.info("数据源 %s 已手动摘除，短路 %s", name, fn.__name__)
                return empty() if callable(empty) else empty
            return fn(*args, **kwargs)
        return wrapped
    return deco


# ============================================================
# 工具
# ============================================================

def to_float(v: Any) -> Optional[float]:
    """宽松转 float。东财对停牌/无数据返回 "-" 或 ""，一律转 None（不估算）。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s in ("", "-", "--", "None", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None
