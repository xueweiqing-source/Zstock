# MySQL 调优配置镜像
#
# 为什么不直接把 mysql-tuning.cnf 用 volumes 挂进去：
#   mysqld 启动时会**静默忽略** world-writable 的配置文件
#   （`[Warning] World-writable config file ... is ignored`）。
#   Windows/Docker Desktop 的 bind mount 会把文件呈现成 0777，宿主 chmod 不生效，
#   于是 max_connections / performance_schema / default-time-zone 全部悄悄不生效。
#   COPY 进镜像后权限是 0644，行为在 Windows 与 Linux 上一致。
#
# 改完 mysql-tuning.cnf 需要重新构建：docker compose build mysql && docker compose up -d mysql
FROM mysql:8.0

# 构建上下文是 deploy/（见 docker-compose.yml），配置文件在 deploy/mysql-tuning.cnf
COPY mysql-tuning.cnf /etc/mysql/conf.d/zstock-tuning.cnf
