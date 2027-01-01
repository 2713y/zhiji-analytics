from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.app.core.config import Settings
from backend.scripts.backup_db import _backup_sqlite


def _make_db(path: Path, rows: int) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE garments (id INTEGER PRIMARY KEY, code TEXT)")
        conn.execute("CREATE TABLE rental_orders (id INTEGER PRIMARY KEY, garment_id INTEGER)")
        conn.executemany("INSERT INTO garments (code) VALUES (?)", [(f"G{i:05d}",) for i in range(rows)])
        conn.executemany(
            "INSERT INTO rental_orders (garment_id) VALUES (?)", [(i % max(rows, 1),) for i in range(rows * 2)]
        )


def _counts(path: Path) -> tuple[int, int]:
    with sqlite3.connect(path) as conn:
        garments = conn.execute("SELECT count(*) FROM garments").fetchone()[0]
        orders = conn.execute("SELECT count(*) FROM rental_orders").fetchone()[0]
    return garments, orders


def test_backup_sqlite_copies_all_rows(tmp_path: Path) -> None:
    source = tmp_path / "zhiji.db"
    _make_db(source, rows=50)

    target = tmp_path / "backups" / "zhiji-backup.db"
    _backup_sqlite(source, target)

    assert target.exists()
    assert _counts(target) == (50, 100)
    # 源库仍在，备份是独立文件
    assert _counts(source) == (50, 100)


def test_backup_sqlite_rejects_missing_source(tmp_path: Path) -> None:
    try:
        _backup_sqlite(tmp_path / "nope.db", tmp_path / "out.db")
    except SystemExit as exc:
        assert "不存在" in str(exc)
    else:  # pragma: no cover - 明确失败比静默通过好
        raise AssertionError("缺失的源库应当报错")


def test_docs_are_disabled_by_default() -> None:
    assert Settings.model_fields["enable_docs"].default is False


def test_compose_and_entrypoint_guards_exist() -> None:
    """生产加固的配置不能悄悄丢：docs 开关、日志轮转、备份脚本都要在仓库里。"""
    root = Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    entrypoint = (root / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    env_example = (root / ".env.example").read_text(encoding="utf-8")

    assert "ZHIJI_ENABLE_DOCS" in compose and "logging:" in compose
    assert "--ssl-certfile" in entrypoint
    assert "ZHIJI_BACKUP_DIR" in env_example
    for script in ("backup.sh", "restore.sh", "healthcheck.sh"):
        assert (root / "scripts" / script).exists()
