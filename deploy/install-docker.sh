#!/bin/bash
# Zstock Docker 部署脚本（目标：已有 Docker + mysql:8.0 镜像的服务器）
# 用法：bash deploy/install-docker.sh
set -euo pipefail

APP_DIR=/var/www/stock-forecast
NGINX_CONF=/etc/nginx/conf.d/znote.conf
ENV_FILE="$APP_DIR/.env"
STAMP=$(date +%Y%m%d%H%M%S)

cd "$APP_DIR"

echo "== 1. 备份 nginx 配置 =="
cp -a "$NGINX_CONF" "${NGINX_CONF}.bak_${STAMP}"
echo "备份 -> ${NGINX_CONF}.bak_${STAMP}"

echo "== 2. 生成 .env（凭据，权限 600，已 gitignore） =="
if [ -f "$ENV_FILE" ]; then
  echo ".env 已存在，保留现有凭据"
else
  umask 077
  ADMIN_PW=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' | head -c 20)
  ROOT_PW=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' | head -c 24)
  DB_PW=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' | head -c 24)
  SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  cat > "$ENV_FILE" <<EOF
# ---- Web 鉴权 ----
SF_ADMIN_USER=admin
SF_ADMIN_PASSWORD=${ADMIN_PW}
SF_SECRET_KEY=${SECRET}

# ---- MySQL（容器初始化用）----
DB_ROOT_PASSWORD=${ROOT_PW}
MYSQL_DATABASE=zstock
MYSQL_USER=zstock
MYSQL_PASSWORD=${DB_PW}

# ---- LLM 研判（可选，不填则降级为规则叙事）----
#LLM_API_BASE=https://api.deepseek.com/v1
#LLM_API_KEY=
#LLM_MODEL=deepseek-chat

# ---- 反代前缀 ----
# 经 nginx 挂在 /forecast/ 时必须为 /forecast（session cookie path 依赖它）。
# 想绕过 nginx 直连 127.0.0.1:8501 调试，把它改成空值 SF_URL_PREFIX=
SF_URL_PREFIX=/forecast

# ---- 可信反代（PRD §12.3：防 XFF 伪造绕过登录锁定）----
# 默认空 = 不信任任何 X-Forwarded-For（直连调试保持空即可）。
# 经宿主机 nginx 反代时填 docker 网关 IP（查法：docker network inspect zstock_net
# 的 Gateway，如 172.21.0.1；网段随重建可能变化，可填整个子网 172.21.0.0/16）。
# 同时把边缘 nginx 的 XFF 改为覆盖式：proxy_set_header X-Forwarded-For \$remote_addr;
#SF_TRUSTED_PROXIES=172.21.0.0/16
EOF
  echo "已生成 ${ENV_FILE}，登录口令如下（请妥善保存）："
  echo "  账号 admin"
  echo "  口令 ${ADMIN_PW}"
fi
chmod 600 "$ENV_FILE"

echo "== 3. 构建镜像 =="
# mysql-tuning.cnf 由 deploy/mysql/Dockerfile 打进镜像（不再用 bind mount）：
# mysqld 会静默忽略 world-writable 的配置文件，而 Windows/Docker Desktop 的挂载
# 固定呈现 0777，挂载方式下时区/内存/连接数会全部失效。改了 cnf 必须重新 build。
docker compose build

echo "== 4. 代理网络（国外 RSS 必需，PRD D10） =="
# web 容器通过 zstock_proxy_net 访问独立代理容器 zstock-proxy（deploy/proxy/）。
# 网络不存在时 compose 会因 external 网络缺失而直接失败，故先建。
docker network create zstock_proxy_net >/dev/null 2>&1 || true
if [ -f "$APP_DIR/deploy/proxy/docker-compose.yml" ] && \
   docker compose -f "$APP_DIR/deploy/proxy/docker-compose.yml" config -q 2>/dev/null; then
  echo "启动独立代理容器（配置缺失则跳过，国外消息栏会降级为空）"
  docker compose -f "$APP_DIR/deploy/proxy/docker-compose.yml" up -d || \
    echo "代理容器启动失败：国外 RSS 将不可用，国内消息栏不受影响"
fi

echo "== 5. 启动（web + mysql） =="
docker compose up -d
echo "等待 MySQL 就绪 …"
for i in $(seq 1 30); do
  if docker compose exec -T mysql mysqladmin ping -h localhost -uroot -p"$(grep '^DB_ROOT_PASSWORD=' "$ENV_FILE" | cut -d= -f2)" --silent 2>/dev/null; then
    echo "MySQL 就绪"; break
  fi
  sleep 2
done

echo "== 6. 初始化表结构 =="
# 顺带播种管理员账号：库内 users 表为空时，用 .env 里的 SF_ADMIN_PASSWORD 建第一条
# （password_hash 存 PBKDF2，明文不落库）。库里已有账号时该变量不生效。
docker compose exec -T web python -c "import db; db.init_db(); print('表结构 OK')"
docker compose exec -T web python -c "
import db as D
u = D.list_users()
print('登录账号：' + (', '.join(x['username'] for x in u) if u else '（无）'))
if any(x['must_change'] for x in u):
    print('  仍是首启播种的口令，建议登录后调 POST /api/account/password 改密')
" || true

echo "== 7. 同步交易日历（market_calendar） =="
# 交易日历决定"今天是否开市""次一交易日是哪天"。表空时服务会降级成
# "周一至周五就是交易日"（calendar_verified=false），遇到春节/国庆会在
# 休市日产预测（僵尸预测），并污染后续回测基准。
# 历史段由指数日线反推、未来段由工作日−法定假期生成，失败不阻塞部署。
docker compose exec -T web python deploy/sync_calendar.py || \
  echo "日历同步失败（可稍后手动重跑：docker compose exec web python deploy/sync_calendar.py）"

echo "== 8. 同步全量个股主数据（stock_master） =="
# M2 股票池搜索与 M3 回测标的都靠它：全量 A 股约 5900 / 港股约 2900，实时打外网
# 不可能满足 P95 < 300ms，必须落本地库。约 90 页 × 0.35s 限速，实测 ~50s。
# 热点池拉空时脚本会自己中止（避免清空 is_hot），失败不阻塞部署。
docker compose exec -T web python deploy/sync_stock_master.py --markets A,HK || \
  echo "主数据同步失败（可稍后手动重跑：docker compose exec web python deploy/sync_stock_master.py）"

echo "== 9. 历史数据迁移 =="
# 2.0 起仅 MySQL（决策 D11），SQLite 迁移脚本已移除；
# 1.x 库升级请用 deploy/migrate_2_0.py（先备份）。
if [ -n "${LEGACY_DB:-}" ]; then
  echo "检测到 LEGACY_DB=${LEGACY_DB}，执行 2.0 迁移 …"
  docker compose exec -T web python deploy/migrate_2_0.py || \
    echo "迁移失败（可稍后手动重跑），继续"
else
  echo "未指定 LEGACY_DB，跳过 1.x 存量迁移"
fi

echo "== 10. 写入 nginx location（已存在则跳过） =="
if ! grep -q "location ^~ /forecast/" "$NGINX_CONF"; then
  TMPF=$(mktemp)
  cat "$APP_DIR/deploy/nginx-forecast.conf" > "$TMPF"
  /usr/local/bin/python3.11 - "$NGINX_CONF" "$TMPF" <<'PYEOF'
import sys
conf, frag = sys.argv[1], sys.argv[2]
text = open(conf, encoding='utf-8').read()
block = open(frag, encoding='utf-8').read()
idx = text.rfind('}')
if idx == -1:
    raise SystemExit('cannot find closing brace')
new = text[:idx] + '\n' + block + '\n' + text[idx:]
open(conf, 'w', encoding='utf-8').write(new)
print('nginx conf updated')
PYEOF
  rm -f "$TMPF"
else
  echo "已存在 /forecast/ location，跳过"
fi

echo "== 11. 校验并 reload nginx =="
nginx -t
systemctl reload nginx

echo "== 12. 停掉旧的 systemd 服务（改由 Docker 接管） =="
systemctl disable --now stock-forecast.service 2>/dev/null || true
rm -f /etc/systemd/system/stock-forecast.service
systemctl daemon-reload
echo "旧 systemd 服务已移除"

echo "== 13. 写入 crontab（每日 22:00 流水线 + 每日 08:00 主数据 + 每周日 08:15 日历） =="
CRON_LINE="0 22 * * * cd ${APP_DIR} && /usr/bin/docker compose exec -T web python run_pipeline.py >> /var/log/stock-forecast-cron.log 2>&1"
# 每周日 08:15 刷新交易日历：历史段每次都用最新指数日线覆盖，
# 能自愈临时休市（台风等）；同时把未来段续到新一年。
CAL_LINE="15 8 * * 0 cd ${APP_DIR} && /usr/bin/docker compose exec -T web python deploy/sync_calendar.py >> /var/log/stock-forecast-cron.log 2>&1"
# 每日 08:00 同步全量个股主数据（PRD §6.3.2）：新增/退市/更名/ST 变更每天都能跟上，
# 同时刷新热点标记。约 50s，放在开盘前，不影响 22:00 的分析流水线。
SM_LINE="0 8 * * * cd ${APP_DIR} && /usr/bin/docker compose exec -T web python deploy/sync_stock_master.py --markets A,HK >> /var/log/stock-forecast-cron.log 2>&1"
TMP_CRON=$(mktemp)
crontab -l 2>/dev/null | grep -vE 'run_pipeline.py|sync_calendar.py|sync_stock_master.py' > "$TMP_CRON" || true
echo "$CRON_LINE" >> "$TMP_CRON"
echo "$CAL_LINE" >> "$TMP_CRON"
echo "$SM_LINE" >> "$TMP_CRON"
crontab "$TMP_CRON"
rm -f "$TMP_CRON"
echo "当前 crontab："
crontab -l

echo "== 14. 验收 =="
sleep 2
docker compose ps
echo "-- healthz --"
curl -sS "http://127.0.0.1:8501/healthz" || true
echo ""
echo "-- worker 是否在轮询队列（应有启动日志，之后每轮写心跳） --"
docker compose logs worker --tail 5 || true
echo "-- 未登录应 302 --"
curl -sSI "http://127.0.0.1/forecast/" | head -3 || true
echo "-- 经 nginx 的 healthz --"
curl -sS "http://127.0.0.1/forecast/healthz" || true
echo ""
echo "部署完成。"
echo "  访问：http://36.151.142.130/forecast/"
echo "  登录口令见 ${ENV_FILE}"
echo "  改口令：vi ${ENV_FILE} && docker compose restart web"
echo "  回测 worker：docker compose logs -f worker（异步回测任务由它消费 bt_runs 队列）"
