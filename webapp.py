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

# 表结构与登录账号就位（幂等）：gunicorn 用 `webapp:app` 导入本模块，这里会执行一次。
# 刻意不放进 create_app()——验收脚本会大量反复建 app，不该每次都去动 schema。
# create_app() 不碰 DB 是既有设计，而登录现在依赖 users 表存在（口令落库），
# 所以入口这一层必须补上，否则"只起 web 不起 worker"时登录会因缺表 500。
import db as _db  # noqa: E402

_db.init_db()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8501, debug=False)
