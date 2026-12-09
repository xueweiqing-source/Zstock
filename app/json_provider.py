"""JSON 序列化安全网：非有限浮点（inf / -inf / nan）一律转 None。

背景（P0-4，2026-12-08 实测）：
    Flask 的 `jsonify` 走 `json.dumps`，默认 `allow_nan=True`，会输出
    `{"profit_factor": Infinity}` / `NaN` —— **这不是合法 JSON**，
    浏览器 `JSON.parse` 直接抛错，整个接口响应作废（不是只坏一个字段）。
    典型触发：回测 `profit_factor = float("inf")`（只有盈利、没有亏损交易时）。

策略（两层）：
1. 序列化前递归清洗：非有限浮点 → None（"缺口只标不估"，与项目防幻觉口径一致）；
2. 再用 `allow_nan=False` 兜底：若仍有漏网的非有限值，宁可抛错（500 + 明确日志），
   也不吐非法 JSON 让前端静默崩。

清洗逻辑复用 `services/jsonutil.py`（与 JSON 落盘路径共用同一实现）。

另外统一时间序列化（2026-12-08 实测）：
    MySQL DATETIME 经 pymysql 出来是 `datetime` 对象，Flask 默认编码成 RFC 1123
    （`Tue, 08 Dec 2026 15:49:16 GMT`）——业务时间明明是北京时间却挂了 GMT 后缀，
    前端按字符串比较/展示全错，和其它接口的 `%Y-%m-%d %H:%M:%S` 口径也不一致。
    在各 DAO 里逐个转换必然漏，直接在出口统一。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from flask.json.provider import DefaultJSONProvider

from services.jsonutil import sanitize


class SafeJSONProvider(DefaultJSONProvider):
    """默认 provider + 非有限值清洗 + allow_nan=False 兜底 + 时间统一格式。"""

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        kwargs.setdefault("allow_nan", False)
        return super().dumps(sanitize(obj), **kwargs)

    @staticmethod
    def default(o: Any) -> Any:
        # datetime 是 date 的子类，必须先判 datetime
        if isinstance(o, datetime):
            return o.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(o, date):
            return o.isoformat()
        return DefaultJSONProvider.default(o)
