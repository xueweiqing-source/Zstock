"""JSON 数值安全工具：非有限浮点（inf / -inf / nan）一律转 None。

为什么需要（P0-4，2026-12-08 实测）：
    `json.dumps` 默认 `allow_nan=True`，会把 `float("inf")` 写成 `Infinity`、
    `nan` 写成 `NaN` —— **这不是合法 JSON**。浏览器 `JSON.parse` 直接抛错，
    整个响应/文件作废（不是只坏一个字段）。
    典型触发：回测 `profit_factor`（只有盈利、没有亏损交易时数学上为 ∞）。

口径：非有限值视为"缺口"，转 None 只标不估（与项目防幻觉原则一致），
并用 `allow_nan=False` 兜底 —— 若仍有漏网值，宁可抛错也不产出非法 JSON。

Web 侧见 `app/json_provider.py`（Flask provider，复用本模块的 sanitize）。
"""
from __future__ import annotations

import json
import logging
import math
from typing import Any, IO

log = logging.getLogger("services.jsonutil")

_MAX_DEPTH = 64  # 防异常深递归（正常业务结构远小于此）


def sanitize(obj: Any, _depth: int = 0) -> Any:
    """递归把非有限浮点替换为 None；tuple 转 list（JSON 本就序列化为数组）。"""
    if _depth > _MAX_DEPTH:
        return obj
    if isinstance(obj, float):
        if math.isfinite(obj):
            return obj
        log.warning("JSON 清洗：非有限浮点 %r → None（depth=%s）", obj, _depth)
        return None
    if isinstance(obj, dict):
        return {k: sanitize(v, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v, _depth + 1) for v in obj]
    return obj


def dumps(obj: Any, **kwargs: Any) -> str:
    """json.dumps 的安全版：先清洗，再 allow_nan=False。"""
    kwargs.setdefault("allow_nan", False)
    return json.dumps(sanitize(obj), **kwargs)


def dump(obj: Any, fp: IO[str], **kwargs: Any) -> None:
    """json.dump 的安全版：先清洗，再 allow_nan=False。"""
    kwargs.setdefault("allow_nan", False)
    json.dump(sanitize(obj), fp, **kwargs)
