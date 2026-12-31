import base64
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.qr import verify_qr_payload
from backend.app.models import Garment, SystemMeta

GARMENT_FIELDS = {
    "garment_id",
    "garment_code",
    "public_id",
    "type_id",
    "type_name",
    "size",
    "color",
    "status",
    "purchase_date",
    "created_at",
}
EVENT_FIELDS = {
    "event_id",
    "garment_id",
    "order_id",
    "event_type",
    "occurred_at",
    "detail_json",
}


def data_version(database: sessionmaker[Session]) -> str:
    with database() as session:
        meta = session.get(SystemMeta, "data_version")
        assert meta is not None
        return meta.value


@pytest.mark.parametrize(
    ("keyword", "expected_ids"),
    [
        ("HF-000001", [1]),
        ("g00000004", [4]),
        ("汉服", [1, 2]),
    ],
)
def test_list_keyword_matches_code_public_id_and_type(
    client: TestClient,
    keyword: str,
    expected_ids: list[int],
) -> None:
    response = client.get("/api/v1/garments", params={"keyword": keyword})

    assert response.status_code == 200
    body = response.json()
    assert [item["garment_id"] for item in body["items"]] == expected_ids
    assert body["total"] == len(expected_ids)
    assert all(set(item) == GARMENT_FIELDS for item in body["items"])


def test_list_combined_filters_and_defaults(client: TestClient) -> None:
    response = client.get(
        "/api/v1/garments",
        params={"type_id": 2, "size": "FREE", "status": "AVAILABLE"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["total"] == 1
    assert [item["garment_id"] for item in body["items"]] == [4]


def test_list_pagination_and_page_size_validation(client: TestClient) -> None:
    response = client.get("/api/v1/garments", params={"page": 2, "page_size": 2})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    assert body["page"] == 2
    assert body["page_size"] == 2
    assert [item["garment_id"] for item in body["items"]] == [3, 4]

    invalid = client.get("/api/v1/garments", params={"page_size": 101})
    assert invalid.status_code == 422
    assert set(invalid.json()) == {"code", "message", "details"}
    assert "detail" not in invalid.json()
    assert invalid.json()["code"] == "VALIDATION_ERROR"


def test_create_garment_uses_pending_status_and_mutation_version(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    response = client.post(
        "/api/v1/garments",
        json={"type_id": 2, "size": "XL", "color": "  金色  ", "purchase_date": "2026-12-21"},
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == GARMENT_FIELDS
    assert body == {
        "garment_id": 5,
        "garment_code": "LF-000005",
        "public_id": "g00000005",
        "type_id": 2,
        "type_name": "礼服",
        "size": "XL",
        "color": "金色",
        "status": "PENDING",
        "purchase_date": "2026-12-21",
        "created_at": body["created_at"],
    }
    created_at = datetime.fromisoformat(body["created_at"].replace("Z", "+00:00"))
    assert created_at.utcoffset() is not None
    assert data_version(database) == "2"
    with database() as session:
        garment = session.get(Garment, 5)
        assert garment is not None
        assert garment.status == "PENDING"


def test_create_validation_and_unknown_type_do_not_change_version(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    invalid = client.post(
        "/api/v1/garments",
        json={"type_id": 1, "size": "INVALID", "color": "红", "purchase_date": "2026-12-21"},
    )
    missing = client.post(
        "/api/v1/garments",
        json={"type_id": 999, "size": "M", "color": "红", "purchase_date": "2026-12-21"},
    )

    assert invalid.status_code == 422
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert missing.status_code == 404
    assert missing.json() == {
        "code": "GARMENT_TYPE_NOT_FOUND",
        "message": "服装品类不存在",
        "details": {"type_id": 999},
    }
    assert data_version(database) == "1"


def test_batch_labels_are_real_signed_png_and_read_only(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    response = client.post("/api/v1/garments/labels", json={"garment_ids": [2, 1]})

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["garment_id"] for item in items] == [2, 1]
    assert [item["garment_code"] for item in items] == ["HF-000002", "HF-000001"]
    for item in items:
        assert set(item) == {"garment_id", "garment_code", "qr_payload", "qr_data_url"}
        public_id = f"g{item['garment_id']:08d}"
        assert verify_qr_payload(item["qr_payload"], "pytest-only-secret") == public_id
        prefix = "data:image/png;base64,"
        assert item["qr_data_url"].startswith(prefix)
        assert base64.b64decode(item["qr_data_url"][len(prefix) :]).startswith(b"\x89PNG\r\n\x1a\n")
    assert data_version(database) == "1"


def test_labels_reject_empty_and_missing_ids(client: TestClient) -> None:
    empty = client.post("/api/v1/garments/labels", json={"garment_ids": []})
    missing = client.post("/api/v1/garments/labels", json={"garment_ids": [1, 999]})

    assert empty.status_code == 422
    assert empty.json()["code"] == "VALIDATION_ERROR"
    assert missing.status_code == 404
    assert missing.json()["details"] == {"garment_ids": [999]}


def test_history_is_ordered_by_occurred_at(client: TestClient) -> None:
    response = client.get("/api/v1/garments/1/history")

    assert response.status_code == 200
    body = response.json()
    assert [item["event_id"] for item in body] == [10, 20, 30]
    assert [item["detail_json"]["sequence"] for item in body] == [1, 2, 3]
    assert all(set(item) == EVENT_FIELDS for item in body)
    assert [item["occurred_at"] for item in body] == sorted(item["occurred_at"] for item in body)


def test_history_missing_garment_returns_unified_404(client: TestClient) -> None:
    response = client.get("/api/v1/garments/999/history")

    assert response.status_code == 404
    assert response.json() == {
        "code": "GARMENT_NOT_FOUND",
        "message": "服装不存在",
        "details": {"garment_id": 999},
    }


def test_garment_types_match_frontend_fields(client: TestClient) -> None:
    response = client.get("/api/v1/garment-types")

    assert response.status_code == 200
    assert len(response.json()) == 2
    assert set(response.json()[0]) == {
        "type_id",
        "type_code",
        "type_name",
        "style",
        "daily_rent_cents",
        "deposit_cents",
    }
