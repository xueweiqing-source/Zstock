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
"""
from __future__ import annotations

from typing import Any

from flask.json.provider import DefaultJSONProvider

from services.jsonutil import sanitize


class SafeJSONProvider(DefaultJSONProvider):
    """默认 provider + 非有限值清洗 + allow_nan=False 兜底。"""

    def dumps(self, obj: Any, **kwargs: Any) -> str:
        kwargs.setdefault("allow_nan", False)
        return super().dumps(sanitize(obj), **kwargs)
