"""Zstock 管理平台后端入口：JSON API + Ant Design SPA

**本文件仅保留入口职责**，业务逻辑已拆到：
- `app/__init__.py`        应用工厂 create_app()
- `app/security.py`        登录鉴权 / CSRF / 限流 / 安全头 / URL 前缀中间件
- `app/blueprints/*`       路由（auth / home / predictions / reports / stock /
                            backtest / settings / system）

入口契约保持不变：
- gunicorn：`webapp:app`
- systemd：`webapp:app`
- 直接运行：`python webapp.py`

路由路径与拆分前完全一致，前端 build/src/main.js 无需改动。
"""
from __future__ import annotations

from app import create_app

app = create_app()


if __name__ == "__main__":
    import db as D
    D.init_db()
    app.run(host="127.0.0.1", port=8501, debug=False)
