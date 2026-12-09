# Zstock 预测分析平台
# 基础镜像服务器本地已有，无需外网拉取
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 代码
# 注意：这里是逐文件 COPY，新增顶层目录/模块必须同步加进来，否则容器内 ImportError。
COPY config.py scrapers.py indicators.py indicator_params.py analysis.py llm.py \
     db.py db_schema.py report_gen.py webapp.py run_pipeline.py backtest.py \
     worker.py ./
COPY app/ ./app/
COPY services/ ./services/
COPY templates/ ./templates/
COPY static/ ./static/
COPY deploy/ ./deploy/

RUN mkdir -p /app/data/reports

# 默认起 Web；pipeline 由外层 cron 通过 docker compose exec 触发
EXPOSE 8501
CMD ["gunicorn", "-b", "0.0.0.0:8501", "-w", "1", "--threads", "4", \
     "--timeout", "180", "--max-requests", "10", "--max-requests-jitter", "3", \
     "--access-logfile", "-", "--error-logfile", "-", "webapp:app"]
