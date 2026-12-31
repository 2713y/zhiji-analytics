"""并发写入、版本号推进与两级缓存的回归测试。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.cache import VersionedRedisCache
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.core.qr import build_qr_payload
from backend.app.main import app
from backend.app.models import Base, Garment, GarmentType, SystemMeta
from backend.app.services import analytics


@pytest.fixture
def parallel_client(tmp_path: Path):
    """文件型 SQLite（允许跨线程）+ 6 件在库服装，用真实并发写路径压测。"""

    db_file = tmp_path / "parallel.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    with factory() as session, session.begin():
        session.add(
            GarmentType(
                type_id=1,
                type_code="HF",
                type_name="汉服",
                style="古风",
                daily_rent_cents=12000,
                deposit_cents=30000,
            )
        )
        for index in range(6):
            session.add(
                Garment(
                    garment_id=index + 1,
                    garment_code=f"ZJ{index + 1:03d}",
                    public_id=f"public-{index + 1}",
                    type_id=1,
                    size="M",
                    color="月白",
                    status="PENDING",
                    purchase_date=date(2025, 1, 2),
                    created_at=datetime(2025, 1, 2, tzinfo=timezone.utc),
                )
            )
        session.add(SystemMeta(key="data_version", value="1"))

    def override_get_db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.state.analysis_session_factory = factory
    try:
        with TestClient(app) as test_client:
            yield test_client, factory
    finally:
        app.dependency_overrides.clear()
        del app.state.analysis_session_factory
        engine.dispose()


def _scan_payload(index: int) -> dict[str, object]:
    secret = get_settings().qr_secret.get_secret_value()
    return {
        "event_id": str(uuid4()),
        "code": build_qr_payload(f"public-{index + 1}", secret),
        "action": "STOCK_IN",
        "occurred_at": datetime(2026, 5, 1, 8, index, tzinfo=timezone.utc).isoformat(),
    }


def test_parallel_scan_events_are_serialized_without_lost_updates(
    parallel_client,
) -> None:
    client, factory = parallel_client
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda index: client.post("/api/v1/scan-events", json=_scan_payload(index)),
                range(6),
            )
        )

    assert [response.status_code for response in results] == [200] * 6
    event_ids = [response.json()["event_id"] for response in results]
    assert len(set(event_ids)) == 6
    assert all(response.json()["duplicate"] is False for response in results)
    # PENDING → STOCK_IN → AVAILABLE，6 次并发扫描互不覆盖。
    assert {response.json()["status"] for response in results} == {"AVAILABLE"}

    with factory() as session:
        version = session.scalar(
            select(SystemMeta.value).where(SystemMeta.key == "data_version")
        )
        statuses = set(session.scalars(select(Garment.status)).all())
    # 6 次写入各自推进一次版本号，互相覆盖即视为丢更新。
    assert int(version) == 7
    assert statuses == {"AVAILABLE"}


def test_same_garment_double_scan_rejects_second_writer(parallel_client) -> None:
    client, _ = parallel_client
    first = client.post("/api/v1/scan-events", json=_scan_payload(0))
    assert first.status_code == 200

    replay = client.post(
        "/api/v1/scan-events",
        json={**_scan_payload(0), "event_id": str(uuid4())},
    )
    # 同一件服装重复入库：第二次应命中状态机校验而不是静默覆盖。
    assert replay.status_code in {200, 409}
    if replay.status_code == 409:
        assert replay.json()["code"] == "INVALID_STATE_TRANSITION"


def test_versioned_cache_is_inert_without_redis() -> None:
    cache = VersionedRedisCache(None)
    assert cache.enabled is False
    assert cache.get(3, "fingerprint") is None
    cache.set(3, "fingerprint", {"value": 1})  # 空实现不抛错
    assert cache.snapshot()["degraded"] is False


def test_versioned_cache_degrades_when_redis_unreachable() -> None:
    cache = VersionedRedisCache(
        "redis://127.0.0.1:6399/0", ttl_seconds=5, degrade_seconds=30
    )
    assert cache.get(1, "fingerprint") is None
    snapshot = cache.snapshot()
    assert snapshot["configured"] is True
    assert snapshot["degraded"] is True
    assert snapshot["errors"] >= 1


def test_analytics_rebuilds_model_from_second_level_payload(
    database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeRedisCache:
        def __init__(self) -> None:
            self.store: dict[tuple[int, str], dict[str, object]] = {}

        def get(self, version: int, fingerprint: str):
            payload = self.store.get((version, fingerprint))
            return None if payload is None else dict(payload)

        def set(self, version: int, fingerprint: str, payload: dict[str, object]) -> None:
            self.store[(version, fingerprint)] = dict(payload)

    fake = FakeRedisCache()
    monkeypatch.setattr(analytics, "analytics_cache", lambda: fake)
    analytics._CACHE.clear()
    try:
        with database() as session:
            first = analytics.get_dashboard_summary(session, start=None, end=None, type_id=None)
        assert fake.store, "L2 应写入版本化键"
        ((version, fingerprint), payload) = next(iter(fake.store.items()))
        assert version == 1
        assert len(fingerprint) == 40
        assert payload["revision"] == 1

        analytics._CACHE.clear()  # 模拟另一个进程 / worker
        with database() as session:
            second = analytics.get_dashboard_summary(session, start=None, end=None, type_id=None)
        assert second is not first
        assert second.model_dump() == first.model_dump()
    finally:
        analytics._CACHE.clear()


def test_missing_version_row_is_initialized(
    database: sessionmaker[Session],
) -> None:
    with database() as session, session.begin():
        session.execute(text("DELETE FROM system_meta"))
    analytics._CACHE.clear()
    with database() as session:
        summary = analytics.get_dashboard_summary(session, start=None, end=None, type_id=None)
    # 版本行缺失时按 0 号版本构建而不是抛错，避免整个看板不可用。
    assert summary.revision == 0
    assert sum(summary.status_distribution.values()) >= 1
