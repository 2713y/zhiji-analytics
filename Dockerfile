# syntax=docker/dockerfile:1.7

# ---------- 前端构建 ----------
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 运行时 ----------
FROM python:3.12-slim AS runtime

# 时区数据：TZ=Asia/Shanghai 时 glibc 需要 /usr/share/zoneinfo，slim 镜像默认不带
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

# 低内存相关的进程级旋钮：
# - MALLOC_ARENA_MAX / MALLOC_TRIM_THRESHOLD_ 抑制 glibc 多 arena 造成的 RSS 虚高；
# - 科学计算库默认按 CPU 核数开线程，容器里只留 1 个线程，避免线程栈与副本放大内存。
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    MALLOC_ARENA_MAX=2 \
    MALLOC_TRIM_THRESHOLD_=131072 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 \
    ZHIJI_FRONTEND_DIST=frontend/dist \
    ZHIJI_HOST=0.0.0.0 \
    ZHIJI_PORT=8000 \
    TZ=Asia/Shanghai

COPY --from=ghcr.io/astral-sh/uv:0.11.29 /uv /uvx /bin/

WORKDIR /app

# 先装依赖再拷源码，源码改动不会击穿依赖层缓存
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend ./backend
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

COPY --from=frontend /build/dist ./frontend/dist
COPY zhiji-data-v1 ./zhiji-data-v1
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# /data 必须先是 appuser 的目录：命名卷首次创建时会把镜像里该路径的属主带过去，
# 否则卷根目录归 root，非 root 进程写 SQLite 会报 OperationalError（unable to open database file）。
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data \
    && chmod +x /usr/local/bin/entrypoint.sh
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import os,ssl,sys,urllib.request; s='https' if os.environ.get('ZHIJI_SSL_CERTFILE') else 'http'; c=ssl._create_unverified_context() if s=='https' else None; sys.exit(0 if urllib.request.urlopen(s+'://127.0.0.1:8000/api/v1/health', timeout=3, context=c).status == 200 else 1)"

# 启动流程见 docker/entrypoint.sh：等库 -> alembic 迁移 -> 空库才导种子 -> uvicorn
# worker 数 / 并发上限用 ZHIJI_WORKERS、ZHIJI_LIMIT_CONCURRENCY 覆盖（2G 机器默认 1 worker）
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
