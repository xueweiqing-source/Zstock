"""Blueprint 注册中心

路由路径与拆分前**完全一致**（不加 url_prefix），前端无需改动。
新增 2.0 板块时在此登记即可。
"""
from __future__ import annotations

from flask import Flask

# 顺序无关，但保持可读：系统类放最后（SPA 兜底是 catch-all）
_BLUEPRINT_MODULES = [
    "auth",
    "home",
    "news",
    "predictions",
    "pool",
    "watchlist",
    "reports",
    "stock",
    "backtest",
    "indicators",
    "settings",
    "value_analysis",
    "value_screen",
    "masters",
    "system",
]


def register_blueprints(app: Flask) -> None:
    import importlib

    for name in _BLUEPRINT_MODULES:
        mod = importlib.import_module(f"app.blueprints.{name}")
        app.register_blueprint(mod.bp)
