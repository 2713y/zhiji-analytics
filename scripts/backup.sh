#!/usr/bin/env bash
# 备份织机数据库到宿主机目录，并按天数清理旧文件。
#
#   ZHIJI_BACKUP_DIR=/var/backups/zhiji ZHIJI_BACKUP_KEEP_DAYS=7 ./scripts/backup.sh
#
# SQLite 走容器内 sqlite3 在线备份（服务无需停机）；MySQL 走 mysqldump --single-transaction。
set -euo pipefail
cd "$(dirname "$0")/.."

BACKUP_DIR="${ZHIJI_BACKUP_DIR:-/var/backups/zhiji}"
KEEP_DAYS="${ZHIJI_BACKUP_KEEP_DAYS:-7}"
STAMP="$(date +%F-%H%M%S)"

mkdir -p "$BACKUP_DIR"

if ! docker compose ps --status running --quiet app >/dev/null 2>&1; then
    echo "app 容器未运行，先执行 docker compose up -d" >&2
    exit 1
fi

DB_URL="$(docker compose exec -T app python -c \
    'from backend.app.core.config import get_settings; print(get_settings().database_url)')"

if [[ "$DB_URL" == sqlite* ]]; then
    NAME="zhiji-$STAMP.db"
    INSIDE="/data/backups/$NAME"
    docker compose exec -T app mkdir -p /data/backups
    docker compose exec -T app python -m backend.scripts.backup_db --out "$INSIDE" >/dev/null
    CONTAINER="$(docker compose ps -q app)"
    docker cp "$CONTAINER:$INSIDE" "$BACKUP_DIR/$NAME"
    docker compose exec -T app rm -f "$INSIDE"
    echo "SQLite 备份完成：$BACKUP_DIR/$NAME"
else
    NAME="zhiji-$STAMP.sql.gz"
    docker compose exec -T mysql sh -c \
        'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --quick --no-tablespaces --default-character-set=utf8mb4 "$MYSQL_DATABASE"' \
        | gzip > "$BACKUP_DIR/$NAME"
    echo "MySQL 备份完成：$BACKUP_DIR/$NAME"
fi

# 清理过期备份（只动 zhiji-* 前缀，避免误删别的文件）
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'zhiji-*' -mtime +"$KEEP_DAYS" -delete
echo "已清理 $KEEP_DAYS 天前的旧备份"
