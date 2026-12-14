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
COPY skills/ ./skills/
COPY templates/ ./templates/
COPY static/ ./static/
COPY deploy/ ./deploy/

RUN mkdir -p /app/data/reports

# 默认起 Web；pipeline 由 worker 内的调度线程通过子进程触发（见 services/scheduler.py）
EXPOSE 8501

# --max-requests 的取值是性能红线，改前必读：
#   原先设 10/3 是为了规避"内存限流字典随进程不回收"，但 §9.3 已把任务限流改为
#   task_logs 落库判定，原动机消失，只剩副作用 —— worker 每处理约 11 个请求就重启，
#   进程内 TTL 缓存 / singleflight / 熔断状态 / 日历缓存全部清零，news 调度线程被
#   反复杀掉。实测（2026-12-11）表现为 /api/market/indices 连测
#   `6.25s → 0.005s×10 → 11.22s → 0.01s` 的锯齿，首页三接口并发 5.0~5.6s，
#   直接违反 PRD §1.4「首屏 P95 < 2s」。
#   现设 2000/200：仍保留最终兜底回收（防真实内存泄漏长期累积），但正常使用周期内
#   不会打断缓存。若将来确实观测到 RSS 持续增长，改成 500 并配 mem_limit，**不要**
#   退回个位数。
#   -w 必须保持 1：多 worker 会各自拉起一个 news 调度线程 + 一份 TTL 缓存，造成
#   重复拉取外网与缓存不一致；并发靠 --threads 撑。
CMD ["gunicorn", "-b", "0.0.0.0:8501", "-w", "1", "--threads", "4", \
     "--timeout", "180", "--max-requests", "2000", "--max-requests-jitter", "200", \
     "--access-logfile", "-", "--error-logfile", "-", "webapp:app"]
