"""Back up the configured database into one file.

- SQLite：走 sqlite3 在线备份 API，WAL 下也一致，可在服务运行时执行。
- MySQL：调用 mysqldump --single-transaction，需要容器/主机里有该命令。

用法：
    python -m backend.scripts.backup_db --out /data/backups/zhiji.db
"""

from __future__ import annotations

import argparse
import gzip
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from sqlalchemy.engine import make_url

from backend.app.core.config import get_settings


def _sqlite_path(url: object) -> Path:
    database = make_url(str(url)).database or ""
    if not database:
        raise SystemExit("SQLite URL 里没有文件路径")
    return Path(database).expanduser()


def _backup_sqlite(source: Path, target: Path) -> None:
    if not source.exists():
        raise SystemExit(f"数据库文件不存在：{source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _backup_mysql(database_url: str, target: Path) -> None:
    if shutil.which("mysqldump") is None:
        raise SystemExit("未找到 mysqldump，请在 mysql 容器里执行或安装 mysql-client")
    url = make_url(database_url)
    password = quote(url.password or "", safe="")
    command = [
        "mysqldump",
        f"--host={url.host or '127.0.0.1'}",
        f"--port={url.port or 3306}",
        f"--user={url.username or 'root'}",
        f"--password={password}",
        "--single-transaction",
        "--quick",
        "--no-tablespaces",
        "--default-character-set=utf8mb4",
        url.database or "",
    ]
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as raw:
        stream = gzip.GzipFile(fileobj=raw, mode="wb") if target.suffix == ".gz" else raw
        result = subprocess.run(command, stdout=stream, stderr=subprocess.PIPE, check=False)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()
            raise SystemExit(f"mysqldump 失败：{message}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="备份当前数据库")
    parser.add_argument("--out", required=True, help="备份文件路径（MySQL 可用 .gz 后缀压缩）")
    args = parser.parse_args(argv)

    settings = get_settings()
    target = Path(args.out)
    if settings.database_url.startswith("sqlite"):
        _backup_sqlite(_sqlite_path(settings.database_url), target)
    else:
        _backup_mysql(settings.database_url, target)
    size = target.stat().st_size
    print(f"{target} ({size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
