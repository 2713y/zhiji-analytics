"""Alembic environment: 复用应用 Settings，支持 SQLite / MySQL 双后端。

URL 统一从 ``backend.app.models.Base.metadata`` 与应用配置读取，
部署时通过 ``ZHIJI_DATABASE_URL`` 切换后端，无需修改本文件。
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.core.config import get_settings  # noqa: E402
from backend.app.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    # 允许在容器里用精简 logging 配置运行（alembic.ini 已随仓库提交）。
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    """优先显式 ZHIJI_DATABASE_URL，其次 alembic.ini，最后应用默认值。"""

    explicit = os.environ.get("ZHIJI_DATABASE_URL")
    if explicit:
        return explicit
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return get_settings().database_url


def _configure(**kwargs: object) -> None:
    context.configure(
        version_table="alembic_version",
        compare_type=True,
        compare_server_default=True,
        render_as_batch=kwargs.pop("render_as_batch", False),
        target_metadata=target_metadata,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(url=_database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _database_url()
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url
    is_sqlite = url.startswith("sqlite")
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        _configure(connection=connection, render_as_batch=is_sqlite)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
