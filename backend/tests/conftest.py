import os
from collections.abc import Generator
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("ZHIJI_DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("ZHIJI_QR_SECRET", "pytest-only-secret")
# 既有 138 个用例按"写接口免登录"的历史契约运行（SPEC §2.3 明确允许）。
os.environ.setdefault("ZHIJI_AUTH_ENFORCE_WRITES", "false")
os.environ.setdefault("ZHIJI_RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("ZHIJI_REDIS_URL", "")
os.environ.setdefault("ZHIJI_ADMIN_RESET_TOKEN", "pytest-admin-token")
os.environ.setdefault("ZHIJI_SANDBOX_AUTO_RESET_HOURS", "0")

from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.models import Base, Garment, GarmentType, InventoryEvent, SystemMeta


@pytest.fixture
def database() -> Generator[sessionmaker[Session], None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    with factory() as session, session.begin():
        session.add_all(
            [
                GarmentType(
                    type_id=1,
                    type_code="HF",
                    type_name="汉服",
                    style="古风",
                    daily_rent_cents=12000,
                    deposit_cents=30000,
                ),
                GarmentType(
                    type_id=2,
                    type_code="LF",
                    type_name="礼服",
                    style="欧式",
                    daily_rent_cents=18000,
                    deposit_cents=50000,
                ),
            ]
        )
        garments = [
            (1, "HF-000001", "g00000001", 1, "M", "黛紫", "AVAILABLE"),
            (2, "HF-000002", "g00000002", 1, "L", "青", "PENDING"),
            (3, "LF-000003", "g00000003", 2, "M", "红", "RENTED"),
            (4, "LF-000004", "g00000004", 2, "FREE", "黑", "AVAILABLE"),
        ]
        session.add_all(
            [
                Garment(
                    garment_id=garment_id,
                    garment_code=code,
                    public_id=public_id,
                    type_id=type_id,
                    size=size,
                    color=color,
                    status=status,
                    purchase_date=date(2025, 1, garment_id),
                    created_at=datetime(2025, 1, garment_id, tzinfo=timezone.utc),
                )
                for garment_id, code, public_id, type_id, size, color, status in garments
            ]
        )
        session.add_all(
            [
                InventoryEvent(
                    event_id=30,
                    garment_id=1,
                    order_id=None,
                    event_type="CLEAN_DONE",
                    occurred_at=datetime(2025, 2, 3, tzinfo=timezone.utc),
                    detail_json={"sequence": 3},
                ),
                InventoryEvent(
                    event_id=10,
                    garment_id=1,
                    order_id=None,
                    event_type="STOCK_IN",
                    occurred_at=datetime(2025, 2, 1, tzinfo=timezone.utc),
                    detail_json={"sequence": 1},
                ),
                InventoryEvent(
                    event_id=20,
                    garment_id=1,
                    order_id=None,
                    event_type="CLEAN",
                    occurred_at=datetime(2025, 2, 2, tzinfo=timezone.utc),
                    detail_json={"sequence": 2},
                ),
            ]
        )
        session.add(SystemMeta(key="data_version", value="1"))
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def client(database: sessionmaker[Session]) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        with database() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.state.analysis_session_factory = database
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        del app.state.analysis_session_factory
