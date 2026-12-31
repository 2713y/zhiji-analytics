from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import get_settings

settings = get_settings()
engine = create_engine(settings.database_url, pool_pre_ping=True)


def enable_sqlite_serializable_writes(target: Engine) -> None:
    """让 SQLite 上的写事务以 ``BEGIN IMMEDIATE`` 开启。

    SQLite 没有行锁，``SELECT ... FOR UPDATE`` 会被方言静默丢弃；若两个事务
    都先读到「PENDING」再各自提交，就会出现同一件服装被重复入库的越权状态迁移。
    ``BEGIN IMMEDIATE`` 让事务一开始就拿到写锁，从而把「读-校验-写」整体串行化，
    等价于 MySQL/PostgreSQL 上行锁提供的隔离效果。

    只在 SQLite 生效；MySQL 仍走 InnoDB 行锁，不受影响。
    """

    if target.dialect.name != "sqlite":
        return

    @event.listens_for(target, "connect")
    def _disable_pysqlite_transaction(dbapi_connection, _record) -> None:  # noqa: ANN001
        # 关闭 pysqlite 自带的隐式 BEGIN，改由下面的 begin 钩子显式控制
        dbapi_connection.isolation_level = None

    @event.listens_for(target, "begin")
    def _begin_immediate(connection) -> None:  # noqa: ANN001
        connection.exec_driver_sql("BEGIN IMMEDIATE")


enable_sqlite_serializable_writes(engine)
SessionLocal = sessionmaker(bind=engine, class_=Session, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
