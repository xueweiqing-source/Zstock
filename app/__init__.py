"""Zstock 应用工厂（Flask app factory）

拆自原 webapp.py。webapp.py 现在只保留 `app = create_app()`，
保证 gunicorn `webapp:app` 与 systemd 入口不变。

设计要点：
- root_path 显式指向仓库根：静态目录 static/ 与 SPA 兜底都相对它解析，
  不受本文件所在包目录影响。
- 路由路径**完全不变**（blueprint 不加 url_prefix），前端 build/src/main.js 无需改动。
"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from flask import Flask

import config as C

# 仓库根目录：app/ 的上一级
ROOT = Path(__file__).resolve().parent.parent


def create_app() -> Flask:
    app = Flask(
        "zstock",
        root_path=str(ROOT),
        static_folder="static",
        static_url_path="/static",
    )

    C.validate_security()
    app.secret_key = C.ensure_secret_key()

    # P0-4：非有限浮点（inf/nan）清洗 + allow_nan=False，绝不输出非法 JSON
    from app.json_provider import SafeJSONProvider
    app.json = SafeJSONProvider(app)

    url_prefix = os.environ.get("SF_URL_PREFIX", "/forecast").rstrip("/")

    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_PATH=(url_prefix + "/") if url_prefix else "/",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=C.SESSION_LIFETIME_HOURS),
        MAX_CONTENT_LENGTH=512 * 1024,
    )

    from app.security import init_security
    init_security(app, url_prefix)

    from app.blueprints import register_blueprints
    register_blueprints(app)

    # 消息栏 5 分钟常驻拉取线程（PRD §5.2.1）。
    # 默认关闭：只读路径已支持"过期时后台补拉"，测试/pipeline 不必背一个线程；
    # 生产在 docker-compose 里设 SF_NEWS_SCHEDULER=1 开启。
    if os.environ.get("SF_NEWS_SCHEDULER", "0") == "1":
        from services import news as _news
        _news.start_scheduler()

    return app
