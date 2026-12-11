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

import copy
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


# 对端"立刻掐断连接"的特征串。东财 push2 是 IP 级限流：触发后 0.1s 内断开
# （RemoteDisconnected / Connection aborted），**不是超时、也不是参数错**。
_HARD_DISCONNECT_MARKS = (
    "RemoteDisconnected",
    "Connection aborted",
    "Connection reset",
    "ConnectionResetError",
    "Connection refused",
    "Remote end closed connection",
)


def is_hard_disconnect(exc: BaseException) -> bool:
    """连接被对端主动掐断（限流/封禁信号）→ True。

    这类失败的处置与超时**必须不同**：重试不会成功，只会让封禁窗口更长，并且每次
    重试都要白等退避（HTTP_BACKOFF 1.2s + 2.4s ≈ 3.6s）。PRD §11.2.3 坑 10 已给出
    结论（"HTTP_RETRIES=3 + HTTP_BACKOFF 线性重试会把封禁时间拉长"），此前代码未落实，
    实测代价是首页指数冷启动 5.35s（东财 index_batch 4.23s + breadth 1.73s 全在重试）。
    """
    if isinstance(exc, requests.exceptions.Timeout):
        return False                      # 超时可能是链路抖动，保留重试价值
    text = f"{type(exc).__name__}: {exc}"
    return any(m in text for m in _HARD_DISCONNECT_MARKS)


# ============================================================
# 熔断器（按 host 维度）
# ============================================================

class CircuitBreaker:
    """三态熔断：closed（正常）→ open（短路）→ half_open（试探）

    - closed：放行，统计连续失败；达阈值转 open
    - open：直接短路（不发请求、不重试），冷却期满转 half_open
    - half_open：放行有限次试探，成功即回 closed，失败立即回 open

    **P2-2：冷却指数退避**。原来冷却固定 120s，但东财 push2 的 IP 级封禁通常
    以十分钟计——每 120s 准时去敲 5 次「报到」，失败再开 120s，等于用固定周期
    不断刷新对端的封禁窗口，自己喂自己。现在第 n 次**连续**打开取
    `min(cooldown * factor^(n-1), cooldown_max)`，一次成功即把 n 清零：
    真恢复了就不该继续背惩罚，也别让一次偶发失败把后续请求全部拖进长冷却。
    """

    def __init__(self, fail_threshold: int, cooldown: float, half_open_max: int,
                 cooldown_max: Optional[float] = None, backoff_factor: float = 1.0):
        self.fail_threshold = int(fail_threshold)
        self.cooldown = float(cooldown)
        self.half_open_max = int(half_open_max)
        self.cooldown_max = float(cooldown_max if cooldown_max else cooldown)
        self.backoff_factor = max(1.0, float(backoff_factor))
        self._lock = threading.Lock()
        self._fails: Dict[str, int] = {}
        self._opened_at: Dict[str, float] = {}
        self._half_open_used: Dict[str, int] = {}
        self._opens: Dict[str, int] = {}          # 连续打开次数（退避指数）

    # ---- 内部：需持锁调用 ----
    def _cooldown_for(self, host: str) -> float:
        n = max(1, self._opens.get(host, 1))
        return min(self.cooldown * (self.backoff_factor ** (n - 1)), self.cooldown_max)

    def _open(self, host: str) -> float:
        """打开熔断并把连续打开次数 +1，返回本次生效的冷却秒数（需持锁）"""
        self._opens[host] = self._opens.get(host, 0) + 1
        self._opened_at[host] = time.time()
        self._half_open_used[host] = 0
        return self._cooldown_for(host)

    # ---- 对外 ----
    def allow(self, host: str) -> Tuple[bool, str]:
        """是否放行。返回 (allowed, reason)。half_open 会**消耗**一个试探名额。"""
        with self._lock:
            opened = self._opened_at.get(host)
            if opened is None:
                return True, "closed"
            cd = self._cooldown_for(host)
            elapsed = time.time() - opened
            if elapsed < cd:
                return False, (f"open(冷却剩余 {cd - elapsed:.0f}s / 本轮 {cd:.0f}s，"
                               f"第 {self._opens.get(host, 1)} 次打开)")
            used = self._half_open_used.get(host, 0)
            if used >= self.half_open_max:
                # 试探名额用尽 → 重新计时（并加倍），别在原地无限试探
                cd = self._open(host)
                return False, f"open(试探名额用尽，重新冷却 {cd:.0f}s)"
            self._half_open_used[host] = used + 1
            return True, "half_open"

    def peek(self, host: str) -> Tuple[bool, str]:
        """只读预判：现在发请求会不会被短路。**不消耗** half_open 试探名额。

        给调用方在「明知这颗源大概率不可用」时提前降级用：省掉一次注定失败的
        往返，也把试探名额留给真正需要它的请求（见 pool._indices_with_fallback）。
        """
        with self._lock:
            opened = self._opened_at.get(host)
            if opened is None:
                return True, "closed"
            cd = self._cooldown_for(host)
            elapsed = time.time() - opened
            if elapsed < cd:
                return False, f"open(冷却剩余 {cd - elapsed:.0f}s)"
            if self._half_open_used.get(host, 0) >= self.half_open_max:
                return False, "open(试探名额用尽)"
            return True, "half_open"

    def record_success(self, host: str) -> None:
        with self._lock:
            self._fails.pop(host, None)
            self._opened_at.pop(host, None)
            self._half_open_used.pop(host, None)
            # 真恢复 → 退避次数清零，下次再故障从基础冷却重新开始
            self._opens.pop(host, None)

    def record_failure(self, host: str) -> None:
        with self._lock:
            if host in self._opened_at:
                # half_open 试探失败 → 立即重新打开，并加倍退避
                cd = self._open(host)
                log.warning("熔断重新打开 %s（第 %d 次连续打开，冷却 %ds）",
                            host, self._opens[host], cd)
                return
            n = self._fails.get(host, 0) + 1
            self._fails[host] = n
            if n >= self.fail_threshold:
                cd = self._open(host)
                log.warning("熔断打开 %s（连续失败 %d 次，第 %d 次打开，冷却 %ds）",
                            host, n, self._opens[host], cd)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            hosts: Dict[str, Any] = {}
            for h, t in self._opened_at.items():
                cd = self._cooldown_for(h)
                hosts[h] = {
                    "opens": self._opens.get(h, 1),
                    "cooldown": round(cd, 1),
                    "cooldown_left": round(max(0.0, cd - (now - t)), 1),
                }
            return {"open_hosts": hosts, "fail_counts": dict(self._fails)}


breaker = CircuitBreaker(
    fail_threshold=C.CB_FAIL_THRESHOLD,
    cooldown=C.CB_COOLDOWN_SECONDS,
    half_open_max=C.CB_HALF_OPEN_MAX,
    cooldown_max=getattr(C, "CB_COOLDOWN_MAX_SECONDS", None),
    backoff_factor=getattr(C, "CB_BACKOFF_FACTOR", 1.0),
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
        self._last_req: Dict[str, float] = {}      # 按 host 记上次请求时刻

    def _throttle(self, host: str) -> None:
        """礼貌限速：同一 host 任意两次请求间隔 >= REQUEST_INTERVAL

        **按 host 而非全局**（P2-2）。限流是对端的策略，东财和腾讯互不相干；
        原来的全局锁让两个源互相排队——一次完整刷新约 10 个请求，等于给自己
        钉了 10 × 0.12s = 1.2s 的硬地板（实测首页 index_cards 1.20s 就是这么来的）。
        按 host 之后腾讯那 1 个请求不必等东财的 3 个，实测降到 0.5s 级，
        而对每个对端的礼貌间隔**一点没放松**。
        """
        with self._rate_lock:
            gap = C.REQUEST_INTERVAL - (time.time() - self._last_req.get(host, 0.0))
            if gap > 0:
                time.sleep(gap)
            self._last_req[host] = time.time()

    def request(self, method: str, url: str, **kwargs) -> Any:
        host = urlparse(url).netloc or "unknown"
        # P2-2：允许调用方给"最佳努力"请求降重试次数（指数有 index_daily 兜底，
        # 对着一个正在限流的对端重试三次，恰恰是把自己的封禁时间拉长的行为）
        retries = int(kwargs.pop("retries", 0) or 0) or C.HTTP_RETRIES
        # 允许调用方覆盖超时（指数类最佳努力请求用更短的 INDEX_HTTP_TIMEOUT）
        timeout = kwargs.pop("timeout", C.HTTP_TIMEOUT)
        allowed, reason = breaker.allow(host)
        if not allowed:
            log.debug("熔断短路 %s %s", host, reason)
            return None

        last_err = None
        for i in range(retries):
            try:
                self._throttle(host)
                resp = self.session.request(method, url, timeout=timeout, **kwargs)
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
                if i < retries - 1:
                    time.sleep(C.HTTP_BACKOFF * (i + 1))
            except Exception as e:  # noqa: BLE001
                last_err = e
                # 连接被对端立刻掐断（IP 级限流/封禁）→ **不重试**，立即计一次失败。
                # 理由见 is_hard_disconnect() 的 docstring：重试不会成功，只会拉长
                # 封禁窗口 + 白等 3.6s 退避。快速失败能让熔断在几秒内打开，之后
                # 冷却期内全短路（不发包、不等待），首页不再出现 5s 级尖峰。
                if is_hard_disconnect(e):
                    breaker.record_failure(host)
                    log.warning("%s 连接被拒（不重试，加速熔断）%s: %s", method, url, e)
                    return None
                # 重试内不计数（否则 阈值/重试次数 个请求就误熔断），
                # 但若熔断已打开则立即中止，不再放大限流
                if not breaker.allow(host)[0]:
                    log.warning("重试中止（熔断已开）%s: %s", url, last_err)
                    return None
                if i < retries - 1:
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

    **`empty` 必须每次深拷贝再返回**（2026-12-11 实测踩坑）：
    装饰器大多写成 `@source_gate("eastmoney", [])`，`[]` 是**同一个列表对象**。
    原来直接 `return empty`，而调用方普遍是
        rows = EM.fetch_index_batch(...)   # 拿到的就是这个共享的空列表
        rows.append(tencent_row)           # 把腾讯的兜底结果追加进去了
    于是一次请求污染了模块级的"空值"，下一次、下一个分组拿到的都是被写脏的那份。
    实测后果：把东财摘除后，`fetch_market_overview()` 的四个分组
    （a_shares / hk / us / europe）返回**同一份累积列表**，
    每个分组都含全部 10 只实时指数 → 首页指数栏从 19 张变成 63 张卡片。
    深拷贝对 `[]`/`{}`/`()` 这些空容器的成本可忽略，却彻底断掉这条污染路径。
    """
    def deco(fn):
        import functools

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            if not C.source_enabled(name):
                log.info("数据源 %s 已手动摘除，短路 %s", name, fn.__name__)
                return empty() if callable(empty) else copy.deepcopy(empty)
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
