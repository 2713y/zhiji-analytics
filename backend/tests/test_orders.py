from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import (
    Customer,
    Garment,
    InventoryEvent,
    OrderItem,
    RentalOrder,
    SystemMeta,
)

ORDER_FIELDS = {
    "order_id",
    "order_no",
    "customer_id",
    "customer_name",
    "status",
    "rented_at",
    "due_at",
    "returned_at",
    "total_cents",
    "created_at",
}
ITEM_FIELDS = {
    "order_item_id",
    "order_id",
    "garment_id",
    "garment_code",
    "type_name",
    "daily_rent_cents",
    "rental_days",
    "subtotal_cents",
}


def order_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "customer_name": "测试剧团",
        "phone": "13800000000",
        "rented_at": "2026-12-22T10:00:00+08:00",
        "due_at": "2026-12-24T11:00:00+08:00",
        "garment_ids": [1, 4],
    }
    payload.update(overrides)
    return payload


def data_version(database: sessionmaker[Session]) -> str:
    with database() as session:
        meta = session.get(SystemMeta, "data_version")
        assert meta is not None
        return meta.value


def row_count(session: Session, model: type[Any]) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_create_two_garments_calculates_amounts_and_inventory(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    response = client.post("/api/v1/orders", json=order_payload())

    assert response.status_code == 201
    body = response.json()
    assert set(body) == ORDER_FIELDS | {"items"}
    assert body["order_id"] == 1
    assert body["order_no"] == "ZJ20261222000001"
    assert body["customer_id"] == 1
    assert body["customer_name"] == "测试剧团"
    assert body["status"] == "ACTIVE"
    assert body["rented_at"] == "2026-12-22T02:00:00Z"
    assert body["due_at"] == "2026-12-24T03:00:00Z"
    assert body["returned_at"] is None
    assert body["total_cents"] == 90000
    assert len(body["items"]) == 2
    assert all(set(item) == ITEM_FIELDS for item in body["items"])
    assert [item["garment_id"] for item in body["items"]] == [1, 4]
    assert [item["daily_rent_cents"] for item in body["items"]] == [12000, 18000]
    assert [item["rental_days"] for item in body["items"]] == [3, 3]
    assert [item["subtotal_cents"] for item in body["items"]] == [36000, 54000]
    assert all(type(item["subtotal_cents"]) is int for item in body["items"])
    assert type(body["total_cents"]) is int

    with database() as session:
        assert session.get(Garment, 1).status == "RENTED"
        assert session.get(Garment, 4).status == "RENTED"
        events = session.scalars(
            select(InventoryEvent)
            .where(InventoryEvent.order_id == 1)
            .order_by(InventoryEvent.event_id)
        ).all()
        assert [event.garment_id for event in events] == [1, 4]
        assert [event.event_type for event in events] == ["CHECK_OUT", "CHECK_OUT"]
        assert all(event.detail_json == {"order_no": body["order_no"]} for event in events)
        assert row_count(session, RentalOrder) == 1
        assert row_count(session, OrderItem) == 2
        assert row_count(session, Customer) == 1
    assert data_version(database) == "2"


def test_create_subday_rental_uses_one_day_and_reuses_customer(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    first = client.post(
        "/api/v1/orders",
        json=order_payload(
            due_at="2026-12-22T10:30:00+08:00",
            garment_ids=[1],
        ),
    )
    second = client.post(
        "/api/v1/orders",
        json=order_payload(customer_name="另一个名称", garment_ids=[4]),
    )

    assert first.status_code == 201
    assert first.json()["total_cents"] == 12000
    assert first.json()["items"][0]["rental_days"] == 1
    assert second.status_code == 201
    assert second.json()["customer_id"] == first.json()["customer_id"]
    assert second.json()["customer_name"] == "测试剧团"
    with database() as session:
        assert row_count(session, Customer) == 1


@pytest.mark.parametrize(
    "payload",
    [
        order_payload(garment_ids=[]),
        order_payload(garment_ids=[1, 1]),
        order_payload(due_at="2026-12-22T10:00:00+08:00"),
    ],
)
def test_create_validation_leaves_no_business_data(
    client: TestClient,
    database: sessionmaker[Session],
    payload: dict[str, Any],
) -> None:
    response = client.post("/api/v1/orders", json=payload)

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    with database() as session:
        assert row_count(session, RentalOrder) == 0
        assert row_count(session, OrderItem) == 0
        assert row_count(session, InventoryEvent) == 3
        assert row_count(session, Customer) == 0
        assert session.get(Garment, 1).status == "AVAILABLE"
        assert session.get(Garment, 4).status == "AVAILABLE"
    assert data_version(database) == "1"


def test_partial_garment_conflict_rolls_back_everything(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    response = client.post("/api/v1/orders", json=order_payload(garment_ids=[1, 3]))

    assert response.status_code == 409
    assert response.json() == {
        "code": "GARMENT_UNAVAILABLE",
        "message": "部分服装当前不可租",
        "details": {
            "conflicts": [
                {"garment_id": 3, "garment_code": "LF-000003", "status": "RENTED"}
            ]
        },
    }
    with database() as session:
        assert row_count(session, RentalOrder) == 0
        assert row_count(session, OrderItem) == 0
        assert row_count(session, InventoryEvent) == 3
        assert row_count(session, Customer) == 0
        assert session.get(Garment, 1).status == "AVAILABLE"
        assert session.get(Garment, 3).status == "RENTED"
    assert data_version(database) == "1"


def test_detail_and_all_list_filters(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    first = client.post(
        "/api/v1/orders",
        json=order_payload(
            rented_at="2026-12-20T09:00:00+08:00",
            due_at="2026-12-21T09:00:00+08:00",
            garment_ids=[1],
        ),
    ).json()
    second = client.post(
        "/api/v1/orders",
        json=order_payload(
            customer_name="星光剧组",
            phone="13900000000",
            rented_at="2026-12-21T15:00:00+08:00",
            due_at="2026-12-23T15:00:00+08:00",
            garment_ids=[4],
        ),
    ).json()
    with database() as session, session.begin():
        order = session.get(RentalOrder, second["order_id"])
        assert order is not None
        order.status = "COMPLETED"
        order.returned_at = order.due_at

    listed = client.get("/api/v1/orders")
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 2
    assert [item["order_id"] for item in body["items"]] == [second["order_id"], first["order_id"]]
    assert all(set(item) == ORDER_FIELDS for item in body["items"])

    cases = [
        ({"keyword": first["order_no"]}, first["order_id"]),
        ({"keyword": "星光"}, second["order_id"]),
        ({"start": "2026-12-20", "end": "2026-12-20"}, first["order_id"]),
        ({"category": "汉服"}, first["order_id"]),
        ({"category": "礼服"}, second["order_id"]),
        ({"status": "COMPLETED"}, second["order_id"]),
    ]
    for params, expected_id in cases:
        response = client.get("/api/v1/orders", params=params)
        assert response.status_code == 200
        assert [item["order_id"] for item in response.json()["items"]] == [expected_id]

    page = client.get("/api/v1/orders", params={"page": 2, "page_size": 1})
    assert page.status_code == 200
    assert page.json()["total"] == 2
    assert [item["order_id"] for item in page.json()["items"]] == [first["order_id"]]

    detail = client.get(f"/api/v1/orders/{second['order_id']}")
    assert detail.status_code == 200
    assert set(detail.json()) == ORDER_FIELDS | {"items"}
    assert detail.json()["rented_at"] == second["rented_at"]
    assert detail.json()["due_at"] == second["due_at"]
    assert detail.json()["items"] == second["items"]
    assert detail.json()["items"][0]["garment_code"] == "LF-000004"
    assert detail.json()["items"][0]["type_name"] == "礼服"
    assert detail.json()["total_cents"] == sum(
        item["subtotal_cents"] for item in detail.json()["items"]
    )

    missing = client.get("/api/v1/orders/999")
    assert missing.status_code == 404
    assert missing.json()["code"] == "ORDER_NOT_FOUND"
