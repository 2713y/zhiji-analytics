#!/usr/bin/env bash
# 从备份恢复（会短暂停机；先确认 app 容器在运行以读出数据库类型）
#
#   ./scripts/restore.sh /var/backups/zhiji/zhiji-2026-01-02-001122.db        # SQLite
#   ./scripts/restore.sh /var/backups/zhiji/zhiji-2026-01-02-001122.sql.gz    # MySQL
set -euo pipefail
cd "$(dirname "$0")/.."

FILE="${1:?用法: scripts/restore.sh <备份文件> [--yes]}"
CONFIRM="${2:-}"
if [[ ! -f "$FILE" ]]; then
    echo "备份文件不存在：$FILE" >&2
    exit 1
fi
if [[ -d "$FILE" ]]; then
    echo "请传备份文件本身，不是目录" >&2
    exit 1
fi

ABS_DIR="$(cd "$(dirname "$FILE")" && pwd)"
ABS="$ABS_DIR/$(basename "$FILE")"

if [[ "$CONFIRM" != "--yes" ]]; then
    echo "即将用 $(basename "$ABS") 覆盖当前数据库，app 容器会停机重启。"
    read -r -p "确认请输入 yes：" answer
    [[ "$answer" == "yes" ]] || { echo "已取消"; exit 1; }
fi

docker compose ps --status running --quiet app >/dev/null 2>&1 || {
    echo "app 容器未运行；先 docker compose up -d 再恢复" >&2
    exit 1
}

case "$ABS" in
    *.db)
        docker compose stop app
        docker compose run --rm --no-deps \
            -v "$ABS_DIR:/backup:ro" \
            -e BACKUP_NAME="$(basename "$ABS")" \
            --entrypoint sh \
            app -c 'rm -f /data/zhiji.db /data/zhiji.db-wal /data/zhiji.db-shm && cp "/backup/$BACKUP_NAME" /data/zhiji.db'
        echo "SQLite 已恢复，正在重启 app"
        ;;
    *.sql.gz|*.gz)
        docker compose stop app
        gunzip -c "$ABS" | docker compose exec -T mysql sh -c \
            'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'
        echo "MySQL 已恢复，正在重启 app"
        ;;
    *)
        echo "无法识别的备份后缀：$ABS（预期 .db 或 .sql.gz）" >&2
        exit 1
        ;;
esac

docker compose up -d app
sleep 5
docker compose ps app
echo "恢复完成，请访问 /api/v1/health 确认数据库为 ok"
