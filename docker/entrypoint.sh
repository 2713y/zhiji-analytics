#!/usr/bin/env sh
# 容器启动脚本：等待数据库 -> 建表/迁移 -> 幂等导入种子数据 -> 启动 uvicorn
# 所有步骤都可用环境变量关掉，便于在 2G/4G 学生机上按需取舍。
set -eu

: "${ZHIJI_HOST:=0.0.0.0}"
: "${ZHIJI_PORT:=8000}"
: "${ZHIJI_WORKERS:=1}"
: "${ZHIJI_LIMIT_CONCURRENCY:=64}"
: "${ZHIJI_TIMEOUT_KEEP_ALIVE:=30}"
: "${ZHIJI_SEED_ON_BOOT:=1}"
: "${ZHIJI_DB_WAIT_SECONDS:=120}"

echo "[entrypoint] 数据库：${ZHIJI_DATABASE_URL:-<未设置>}"

# 1) 等数据库就绪：SQLite 立即返回；MySQL 在建库后仍可能拒绝连接，这里退避重试
python - <<'PY'
import os
import time

from sqlalchemy import create_engine, text

url = os.environ["ZHIJI_DATABASE_URL"]
deadline = time.monotonic() + float(os.environ.get("ZHIJI_DB_WAIT_SECONDS", "120"))
engine = create_engine(url, pool_pre_ping=True)
attempt = 0
while True:
    attempt += 1
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print(f"[entrypoint] 数据库已就绪（第 {attempt} 次尝试）")
        break
    except Exception as exc:  # noqa: BLE001 - 启动期任何异常都只表示「还没准备好」
        if time.monotonic() > deadline:
            raise SystemExit(f"[entrypoint] 等待数据库超时：{exc}") from exc
        print(f"[entrypoint] 数据库未就绪（第 {attempt} 次）：{type(exc).__name__}")
        time.sleep(2)
PY

# 2) 建表 / 增量迁移（空库时等价于建全表，已有库时补齐新版本）
alembic upgrade head

# 3) 幂等导入：只在业务表为空时灌入 16.4 万行冻结数据集，重启不会重复写
if [ "${ZHIJI_SEED_ON_BOOT}" = "1" ]; then
    python - <<'PY'
import os
from pathlib import Path

from sqlalchemy import create_engine, func, select

from backend.app.importers.csv_import import import_csv_data
from backend.app.models import Garment

engine = create_engine(os.environ["ZHIJI_DATABASE_URL"])
with engine.connect() as conn:
    count = conn.execute(select(func.count()).select_from(Garment)).scalar_one()
if count:
    print(f"[entrypoint] 已有 {count} 件服装，跳过种子导入")
else:
    data_dir = Path(os.environ.get("ZHIJI_SEED_DATA_DIR", "zhiji-data-v1/generated_data"))
    result = import_csv_data(engine, data_dir, replace=False)
    rows = sum(result.counts.values())
    print(f"[entrypoint] 种子导入完成：{result.status}，{rows} 行")
PY
else
    echo "[entrypoint] ZHIJI_SEED_ON_BOOT=0，跳过种子导入"
fi

# 4) 启动应用：worker 数与并发上限都可覆盖，默认按「低内存单机」取值
echo "[entrypoint] 启动 uvicorn：workers=${ZHIJI_WORKERS} 并发上限=${ZHIJI_LIMIT_CONCURRENCY}"

# 不套 Nginx 时可直接让 uvicorn 终止 TLS（ZHIJI_SSL_CERTFILE/KEYFILE，需把证书挂进容器）
if [ -n "${ZHIJI_SSL_CERTFILE:-}" ] && [ -n "${ZHIJI_SSL_KEYFILE:-}" ]; then
    echo "[entrypoint] 启用 HTTPS 直连：${ZHIJI_SSL_CERTFILE}"
    exec uvicorn backend.app.main:app \
        --host "${ZHIJI_HOST}" \
        --port "${ZHIJI_PORT}" \
        --workers "${ZHIJI_WORKERS}" \
        --limit-concurrency "${ZHIJI_LIMIT_CONCURRENCY}" \
        --timeout-keep-alive "${ZHIJI_TIMEOUT_KEEP_ALIVE}" \
        --ssl-certfile "${ZHIJI_SSL_CERTFILE}" \
        --ssl-keyfile "${ZHIJI_SSL_KEYFILE}" \
        --no-server-header
else
    exec uvicorn backend.app.main:app \
        --host "${ZHIJI_HOST}" \
        --port "${ZHIJI_PORT}" \
        --workers "${ZHIJI_WORKERS}" \
        --limit-concurrency "${ZHIJI_LIMIT_CONCURRENCY}" \
        --timeout-keep-alive "${ZHIJI_TIMEOUT_KEEP_ALIVE}" \
        --no-server-header
fi
