import asyncio
import json
from datetime import datetime, timezone
from queue import Empty
from typing import cast
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.errors import BusinessError
from backend.app.core.events import EventBus, RealtimeEvent, event_bus
from backend.app.core.qr import build_qr_payload
from backend.app.api.events import events_stream
from backend.app.models import SystemMeta
from backend.app.schemas.analytics import AnalysisRunStatusResponse
from backend.app.schemas.scan import ScanEventRequest
from backend.app.services.analysis_coordinator import AnalysisCoordinator
from backend.app.services.mutations import MutationService
from backend.app.services.scan import submit_scan_event


class CommittedVersionBus(EventBus):
    def __init__(self, database: sessionmaker[Session]) -> None:
        super().__init__()
        self.database = database
        self.revision_at_publish: int | None = None

    def publish_data_changed(self, revision: int) -> None:
        with self.database() as session:
            meta = session.get(SystemMeta, "data_version")
            assert meta is not None
            self.revision_at_publish = int(meta.value)
        super().publish_data_changed(revision)


def analysis_status(revision: int, run_id: int, status: str) -> AnalysisRunStatusResponse:
    now = datetime.now(timezone.utc)
    return AnalysisRunStatusResponse(
        run_id=run_id,
        status=status,
        revision=revision,
        started_at=now,
        finished_at=now,
    )


def test_mutation_publishes_after_commit_and_rollback_does_not_publish(
    database: sessionmaker[Session],
) -> None:
    committed_bus = CommittedVersionBus(database)
    subscription = committed_bus.subscribe()
    try:
        with database() as session:
            result = MutationService(session, committed_bus).run(lambda db: "created")
        assert result.revision == 2
        assert committed_bus.revision_at_publish == 2
        event = subscription.get(timeout=0)
        assert event is not None
        assert event.name == "data.changed"
        assert event.payload == {
            "revision": 2,
            "entities": ["garments", "orders", "dashboard", "analytics"],
        }

        rolled_back_bus = EventBus()
        rolled_back_subscription = rolled_back_bus.subscribe()
        try:
            with database() as session, pytest.raises(BusinessError):
                MutationService(session, rolled_back_bus).run(
                    lambda db: (_ for _ in ()).throw(
                        BusinessError(409, "TEST_ROLLBACK", "测试回滚")
                    )
                )
            with pytest.raises(Empty):
                rolled_back_subscription.get(timeout=0)
            with database() as session:
                meta = session.get(SystemMeta, "data_version")
                assert meta is not None and meta.value == "2"
        finally:
            rolled_back_subscription.close()
    finally:
        subscription.close()


def test_scan_idempotent_retry_does_not_publish_or_increment_again(
    database: sessionmaker[Session],
) -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    payload = ScanEventRequest.model_validate(
        {
            "event_id": str(uuid4()),
            "code": build_qr_payload("g00000002", "pytest-only-secret"),
            "action": "STOCK_IN",
            "occurred_at": "2026-12-23T12:00:00+08:00",
        }
    )
    try:
        with database() as session:
            first = submit_scan_event(session, payload, "pytest-only-secret", bus)
            second = submit_scan_event(session, payload, "pytest-only-secret", bus)
        assert first.duplicate is False
        assert second.duplicate is True
        assert first.revision == second.revision == 2
        event = subscription.get(timeout=0)
        assert event is not None and event.payload["revision"] == 2
        with pytest.raises(Empty):
            subscription.get(timeout=0)
        with database() as session:
            meta = session.get(SystemMeta, "data_version")
            assert meta is not None and int(meta.value) == second.revision
    finally:
        subscription.close()


def test_five_changes_are_debounced_to_latest_revision(
    database: sessionmaker[Session],
) -> None:
    async def exercise() -> None:
        bus = EventBus()
        revisions: list[int] = []

        def runner(
            revision: int,
            *,
            session_factory: sessionmaker[Session],
        ) -> AnalysisRunStatusResponse:
            revisions.append(revision)
            return analysis_status(revision, 201, "COMPLETED")

        coordinator = AnalysisCoordinator(bus, database, 0.03, runner)
        observer = bus.subscribe()
        await coordinator.start()
        try:
            for revision in range(2, 7):
                bus.publish_data_changed(revision)
            while True:
                event = await asyncio.to_thread(observer.get, 2)
                assert event is not None
                if event.name == "analysis.ready":
                    assert event.payload == {
                        "revision": 6,
                        "run_id": 201,
                        "algorithms": ["forecast", "associations", "anomalies"],
                    }
                    break
            await asyncio.sleep(0.08)
            assert revisions == [6]
        finally:
            await coordinator.stop()
            observer.close()
        assert bus.subscriber_count == 0

    asyncio.run(exercise())


def test_failed_analysis_emits_failure_event_with_queryable_run_id(
    database: sessionmaker[Session],
) -> None:
    async def exercise() -> None:
        bus = EventBus()

        def runner(
            revision: int,
            *,
            session_factory: sessionmaker[Session],
        ) -> AnalysisRunStatusResponse:
            return analysis_status(revision, 301, "FAILED")

        coordinator = AnalysisCoordinator(bus, database, 0, runner)
        observer = bus.subscribe()
        await coordinator.start()
        try:
            bus.publish_data_changed(7)
            while True:
                event = await asyncio.to_thread(observer.get, 2)
                assert event is not None
                if event.name == "analysis.failed":
                    assert event.payload == {"revision": 7, "run_id": 301}
                    break
                assert event.name == "data.changed"
        finally:
            await coordinator.stop()
            observer.close()

    asyncio.run(exercise())


def test_event_frame_uses_named_event_and_compact_json() -> None:
    frame = RealtimeEvent(
        name="analysis.ready",
        payload={
            "revision": 19,
            "run_id": 201,
            "algorithms": ["forecast", "associations", "anomalies"],
        },
    ).to_sse()
    assert frame == (
        "event: analysis.ready\n"
        'data: {"revision":19,"run_id":201,'
        '"algorithms":["forecast","associations","anomalies"]}\n\n'
    )


def test_sse_headers_heartbeat_named_frames_and_disconnect_cleanup(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.app.api.events.HEARTBEAT_SECONDS", 0.01)
    baseline = event_bus.subscriber_count
    with client.stream("GET", "/api/v1/events/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"
        lines = response.iter_lines()
        assert next(lines) == ": connected"
        assert next(lines) == ""
        assert next(lines) == ": heartbeat"
        assert next(lines) == ""
        assert event_bus.subscriber_count == baseline + 1

        created = client.post(
            "/api/v1/garments",
            json={
                "type_id": 2,
                "size": "XL",
                "color": "金色",
                "purchase_date": "2026-12-23",
            },
        )
        assert created.status_code == 201
        line = next(lines)
        while line.startswith(":"):
            assert next(lines) == ""
            line = next(lines)
        assert line == "event: data.changed"
        data_line = next(lines)
        assert data_line.startswith("data: ")
        assert json.loads(data_line.removeprefix("data: ")) == {
            "revision": 2,
            "entities": ["garments", "orders", "dashboard", "analytics"],
        }
        assert next(lines) == ""


def test_asgi_disconnect_closes_subscription_and_blocked_queue_read() -> None:
    class DisconnectRequest:
        disconnected = False

        async def is_disconnected(self) -> bool:
            return self.disconnected

    async def exercise() -> None:
        request = DisconnectRequest()
        baseline = event_bus.subscriber_count
        response = await events_stream(cast(Request, request))
        body = response.body_iterator
        assert await anext(body) == ": connected\n\n"
        assert event_bus.subscriber_count == baseline + 1
        request.disconnected = True
        with pytest.raises(StopAsyncIteration):
            await anext(body)
        assert event_bus.subscriber_count == baseline

    asyncio.run(exercise())
