from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.qr import build_qr_payload
from backend.app.models import (
    Garment,
    InventoryEvent,
    RentalOrder,
    ScanEvent,
    SystemMeta,
)

SH_TZ = timezone(timedelta(hours=8))
BASE_NOW = datetime.now(SH_TZ).replace(minute=0, second=0, microsecond=0)

RESPONSE_FIELDS = {
    "event_id",
    "duplicate",
    "garment_id",
    "garment_code",
    "action",
    "status",
    "order_id",
    "revision",
    "processed_at",
    "message",
}


def qr_code(garment_id: int) -> str:
    return build_qr_payload(f"g{garment_id:08d}", "pytest-only-secret")


def scan_payload(
    garment_id: int = 1,
    action: str = "CHECK_OUT",
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "event_id": str(uuid4()),
        "code": qr_code(garment_id),
        "action": action,
        "occurred_at": BASE_NOW.isoformat(),
    }
    payload.update(overrides)
    return payload


def create_order(client: TestClient, garment_ids: list[int] = [4]) -> dict[str, Any]:
    response = client.post(
        "/api/v1/orders",
        json={
            "customer_name": "扫码测试剧团",
            "phone": "13800000000",
            "rented_at": (BASE_NOW - timedelta(days=1)).isoformat(),
            "due_at": (BASE_NOW + timedelta(days=1, hours=1)).isoformat(),
            "garment_ids": garment_ids,
        },
    )
    assert response.status_code == 201
    return response.json()


def set_garment_status(
    database: sessionmaker[Session], garment_id: int, status: str
) -> None:
    with database() as session, session.begin():
        garment = session.get(Garment, garment_id)
        assert garment is not None
        garment.status = status


def data_version(database: sessionmaker[Session]) -> str:
    with database() as session:
        meta = session.get(SystemMeta, "data_version")
        assert meta is not None
        return meta.value


def test_invalid_signature_returns_400_without_writes(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    response = client.post(
        "/api/v1/scan-events",
        json=scan_payload(action="STOCK_IN", code="ZJ1.g00000001.invalid"),
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_QR_SIGNATURE"
    with database() as session:
        assert session.scalar(select(func.count()).select_from(ScanEvent)) == 0
        assert session.get(Garment, 1).status == "AVAILABLE"
    assert data_version(database) == "1"


def test_unknown_public_id_returns_404(client: TestClient) -> None:
    code = build_qr_payload("g99999999", "pytest-only-secret")
    response = client.post(
        "/api/v1/scan-events", json=scan_payload(action="STOCK_IN", code=code)
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": "GARMENT_NOT_FOUND",
        "message": "二维码对应的服装不存在",
        "details": {"public_id": "g99999999"},
    }


@pytest.mark.parametrize(
    ("initial_status", "action", "expected_status"),
    [
        ("PENDING", "STOCK_IN", "AVAILABLE"),
        ("CLEANING", "CLEAN", "CLEANING"),
        ("CLEANING", "CLEAN_DONE", "AVAILABLE"),
        ("AVAILABLE", "MAINTENANCE", "MAINTENANCE"),
        ("CLEANING", "MAINTENANCE", "MAINTENANCE"),
        ("PENDING", "RETIRE", "RETIRED"),
        ("AVAILABLE", "RETIRE", "RETIRED"),
        ("CLEANING", "RETIRE", "RETIRED"),
        ("MAINTENANCE", "RETIRE", "RETIRED"),
        ("RETIRED", "RETIRE", "RETIRED"),
    ],
)
def test_legal_non_order_transitions(
    client: TestClient,
    database: sessionmaker[Session],
    initial_status: str,
    action: str,
    expected_status: str,
) -> None:
    set_garment_status(database, 1, initial_status)
    response = client.post("/api/v1/scan-events", json=scan_payload(action=action))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert body["duplicate"] is False
    assert body["garment_id"] == 1
    assert body["garment_code"] == "HF-000001"
    assert body["action"] == action
    assert body["status"] == expected_status
    assert body["order_id"] is None
    assert body["revision"] == 2
    assert body["processed_at"].endswith("Z")
    with database() as session:
        assert session.get(Garment, 1).status == expected_status
        event = session.scalar(
            select(InventoryEvent)
            .where(InventoryEvent.garment_id == 1)
            .order_by(InventoryEvent.event_id.desc())
            .limit(1)
        )
        assert event is not None
        assert event.event_type == action
        assert event.order_id is None
        assert event.detail_json["scan_event_id"] == body["event_id"]


@pytest.mark.parametrize(
    ("initial_status", "action", "allowed_actions"),
    [
        ("AVAILABLE", "STOCK_IN", ["CHECK_OUT", "MAINTENANCE", "RETIRE"]),
        ("RENTED", "CHECK_OUT", ["RETURN"]),
        ("AVAILABLE", "RETURN", ["CHECK_OUT", "MAINTENANCE", "RETIRE"]),
        ("AVAILABLE", "CLEAN", ["CHECK_OUT", "MAINTENANCE", "RETIRE"]),
        ("RENTED", "RETIRE", ["RETURN"]),
        ("PENDING", "CLEAN_DONE", ["STOCK_IN", "RETIRE"]),
    ],
)
def test_invalid_transition_returns_allowed_actions(
    client: TestClient,
    database: sessionmaker[Session],
    initial_status: str,
    action: str,
    allowed_actions: list[str],
) -> None:
    set_garment_status(database, 1, initial_status)
    response = client.post("/api/v1/scan-events", json=scan_payload(action=action))

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_STATE_TRANSITION"
    assert response.json()["details"] == {
        "current_status": initial_status,
        "action": action,
        "allowed_actions": allowed_actions,
    }
    with database() as session:
        assert session.get(Garment, 1).status == initial_status
        assert session.scalar(select(func.count()).select_from(ScanEvent)) == 0


def test_checkout_appends_item_and_duplicate_replay_changes_nothing(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    order = create_order(client)
    payload = scan_payload(order_id=order["order_id"])

    first = client.post("/api/v1/scan-events", json=payload)
    second = client.post("/api/v1/scan-events", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    original = first.json()
    replay = second.json()
    assert set(original) == RESPONSE_FIELDS
    assert original["status"] == "RENTED"
    assert original["order_id"] == order["order_id"]
    assert original["duplicate"] is False
    assert replay["duplicate"] is True
    assert {key: value for key, value in replay.items() if key != "duplicate"} == {
        key: value for key, value in original.items() if key != "duplicate"
    }
    detail = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert len(detail["items"]) == 2
    assert sum(item["garment_id"] == 1 for item in detail["items"]) == 1
    assert detail["total_cents"] == order["total_cents"] + 36000
    assert detail["total_cents"] == sum(item["subtotal_cents"] for item in detail["items"])
    with database() as session:
        assert session.get(Garment, 1).status == "RENTED"
        assert session.scalar(select(func.count()).select_from(ScanEvent)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(InventoryEvent)
                .where(
                    InventoryEvent.garment_id == 1,
                    InventoryEvent.event_type == "CHECK_OUT",
                )
            )
            == 1
        )
    assert data_version(database) == "3"


def test_same_event_id_with_different_content_returns_409(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    payload = scan_payload(garment_id=2, action="STOCK_IN")
    assert client.post("/api/v1/scan-events", json=payload).status_code == 200
    changed = dict(payload, occurred_at=(BASE_NOW + timedelta(seconds=1)).isoformat())

    response = client.post("/api/v1/scan-events", json=changed)

    assert response.status_code == 409
    assert response.json()["code"] == "EVENT_ID_REUSED"
    assert data_version(database) == "2"
    with database() as session:
        assert session.scalar(select(func.count()).select_from(ScanEvent)) == 1
        assert session.scalar(select(func.count()).select_from(InventoryEvent)) == 4


@pytest.mark.parametrize(
    ("field", "value"),
    [("event_id", "not-a-uuid"), ("occurred_at", "not-a-datetime")],
)
def test_invalid_uuid_or_occurred_at_returns_422(
    client: TestClient, field: str, value: str
) -> None:
    response = client.post(
        "/api/v1/scan-events", json=scan_payload(action="STOCK_IN", **{field: value})
    )

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_checkout_requires_an_existing_active_order(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    missing = client.post("/api/v1/scan-events", json=scan_payload())
    unknown = client.post("/api/v1/scan-events", json=scan_payload(order_id=999))
    order = create_order(client)
    with database() as session, session.begin():
        stored_order = session.get(RentalOrder, order["order_id"])
        assert stored_order is not None
        stored_order.status = "COMPLETED"
        stored_order.returned_at = stored_order.due_at
    completed = client.post(
        "/api/v1/scan-events", json=scan_payload(order_id=order["order_id"])
    )

    assert missing.status_code == 400
    assert missing.json()["code"] == "ORDER_REQUIRED"
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "ORDER_NOT_FOUND"
    assert completed.status_code == 409
    assert completed.json()["code"] == "ORDER_NOT_ACTIVE"


def test_return_infers_order_and_completes_after_all_garments_return(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    order = create_order(client, [1, 4])

    partial = client.post(
        "/api/v1/scan-events", json=scan_payload(garment_id=1, action="RETURN")
    )
    assert partial.status_code == 200
    assert partial.json()["order_id"] == order["order_id"]
    assert partial.json()["status"] == "CLEANING"
    partial_order = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert partial_order["status"] == "ACTIVE"
    assert partial_order["returned_at"] is None

    final_at = BASE_NOW + timedelta(hours=1)
    final = client.post(
        "/api/v1/scan-events",
        json=scan_payload(
            garment_id=4,
            action="RETURN",
            order_id=order["order_id"],
            occurred_at=final_at.isoformat(),
        ),
    )
    assert final.status_code == 200
    completed_order = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert completed_order["status"] == "COMPLETED"
    assert completed_order["returned_at"] == final_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    with database() as session:
        assert session.get(Garment, 1).status == "CLEANING"
        assert session.get(Garment, 4).status == "CLEANING"
        returns = session.scalars(
            select(InventoryEvent).where(
                InventoryEvent.order_id == order["order_id"],
                InventoryEvent.event_type == "RETURN",
            )
        ).all()
        assert len(returns) == 2
        assert all(event.order_id == order["order_id"] for event in returns)


def test_partial_return_keeps_overdue_status(
    client: TestClient, database: sessionmaker[Session]
) -> None:
    order = create_order(client, [1, 4])
    with database() as session, session.begin():
        stored_order = session.get(RentalOrder, order["order_id"])
        assert stored_order is not None
        stored_order.rented_at = datetime(2026, 12, 1, 2, tzinfo=timezone.utc)
        stored_order.due_at = datetime(2026, 12, 2, 2, tzinfo=timezone.utc)
        stored_order.created_at = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)

    response = client.post(
        "/api/v1/scan-events", json=scan_payload(garment_id=1, action="RETURN")
    )

    assert response.status_code == 200
    updated = client.get(f"/api/v1/orders/{order['order_id']}").json()
    assert updated["status"] == "OVERDUE"
    assert updated["returned_at"] is None


def test_return_rejects_explicit_order_that_does_not_own_garment(
    client: TestClient,
) -> None:
    owner = create_order(client, [1])
    other = create_order(client, [4])

    response = client.post(
        "/api/v1/scan-events",
        json=scan_payload(garment_id=1, action="RETURN", order_id=other["order_id"]),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "ORDER_MISMATCH"
    assert response.json()["details"]["current_order_id"] == owner["order_id"]
