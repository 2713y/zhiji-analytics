from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import Customer, Garment, OrderItem, RentalOrder, SystemMeta
from backend.app.services.analytics import get_dashboard_summary


@pytest.fixture
def analytics_client(
    client: TestClient,
    database: sessionmaker[Session],
) -> TestClient:
    with database() as session, session.begin():
        session.add(
            Customer(customer_id=1, customer_name="固定剧团", phone="13800000000", notes="")
        )
        session.add(
            Garment(
                garment_id=5,
                garment_code="HF-000005",
                public_id="g00000005",
                type_id=1,
                size="M",
                color="白",
                status="AVAILABLE",
                purchase_date=date(2026, 6, 5),
                created_at=datetime(2026, 6, 5),
            )
        )
        orders = [
            RentalOrder(
                order_id=1,
                order_no="ZJ20260601000001",
                customer_id=1,
                status="COMPLETED",
                rented_at=datetime(2026, 6, 1, 10),
                due_at=datetime(2026, 6, 4, 10),
                returned_at=datetime(2026, 6, 4, 10),
                total_cents=90000,
                created_at=datetime(2026, 6, 1, 9),
            ),
            RentalOrder(
                order_id=2,
                order_no="ZJ20260603000002",
                customer_id=1,
                status="COMPLETED",
                rented_at=datetime(2026, 6, 3, 9),
                due_at=datetime(2026, 6, 5, 9),
                returned_at=datetime(2026, 6, 4, 9),
                total_cents=36000,
                created_at=datetime(2026, 6, 3, 8),
            ),
            RentalOrder(
                order_id=3,
                order_no="ZJ20260630000003",
                customer_id=1,
                status="ACTIVE",
                rented_at=datetime(2026, 6, 30, 10),
                due_at=datetime(2026, 7, 2, 10),
                returned_at=None,
                total_cents=36000,
                created_at=datetime(2026, 6, 30, 9),
            ),
            RentalOrder(
                order_id=4,
                order_no="ZJ20260520000004",
                customer_id=1,
                status="OVERDUE",
                rented_at=datetime(2026, 5, 20, 10),
                due_at=datetime(2026, 5, 22, 10),
                returned_at=None,
                total_cents=24000,
                created_at=datetime(2026, 5, 20, 9),
            ),
        ]
        session.add_all(orders)
        session.add_all(
            [
                OrderItem(
                    order_item_id=1,
                    order_id=1,
                    garment_id=1,
                    daily_rent_cents=12000,
                    rental_days=3,
                    subtotal_cents=36000,
                ),
                OrderItem(
                    order_item_id=2,
                    order_id=1,
                    garment_id=3,
                    daily_rent_cents=18000,
                    rental_days=3,
                    subtotal_cents=54000,
                ),
                OrderItem(
                    order_item_id=3,
                    order_id=2,
                    garment_id=4,
                    daily_rent_cents=18000,
                    rental_days=2,
                    subtotal_cents=36000,
                ),
                OrderItem(
                    order_item_id=4,
                    order_id=3,
                    garment_id=3,
                    daily_rent_cents=18000,
                    rental_days=2,
                    subtotal_cents=36000,
                ),
                OrderItem(
                    order_item_id=5,
                    order_id=4,
                    garment_id=2,
                    daily_rent_cents=12000,
                    rental_days=2,
                    subtotal_cents=24000,
                ),
            ]
        )
        session.get(Garment, 2).status = "RENTED"
    return client


def test_dashboard_summary_uses_business_end_and_covers_all_statuses(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get("/api/v1/dashboard/summary")

    assert response.status_code == 200
    body = response.json()
    assert body["start"] == "2026-06-01"
    assert body["end"] == "2026-06-30"
    assert body["order_count"] == 3
    assert body["rental_count"] == 4
    assert body["revenue_cents"] == 162000
    assert body["average_order_cents"] == 54000
    assert body["available_garments"] == 3
    assert body["active_rentals"] == 2
    assert body["overdue_orders"] == 1
    assert body["status_distribution"] == {
        "PENDING": 0,
        "AVAILABLE": 3,
        "RENTED": 2,
        "CLEANING": 0,
        "MAINTENANCE": 0,
        "RETIRED": 0,
    }
    assert body["revision"] == 1
    assert body["generated_at"].endswith("Z")


def test_dashboard_summary_applies_type_to_orders_and_inventory(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get("/api/v1/dashboard/summary", params={"type_id": 1})

    assert response.status_code == 200
    body = response.json()
    assert (body["order_count"], body["rental_count"], body["revenue_cents"]) == (1, 1, 36000)
    assert body["available_garments"] == 2
    assert body["active_rentals"] == 1
    assert body["overdue_orders"] == 1


def test_trend_fills_missing_days_and_merges_week_and_month(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get(
        "/api/v1/analytics/trend",
        params={"start": "2026-06-01", "end": "2026-06-07", "granularity": "day"},
    )

    assert response.status_code == 200
    body = response.json()
    assert [point["period"] for point in body["points"]] == [
        f"2026-06-{day:02d}" for day in range(1, 8)
    ]
    assert body["points"][0] == {
        "period": "2026-06-01",
        "order_count": 1,
        "rental_count": 2,
        "revenue_cents": 90000,
    }
    assert body["points"][2]["revenue_cents"] == 36000
    assert all(
        point == {
            "period": f"2026-06-{day:02d}",
            "order_count": 0,
            "rental_count": 0,
            "revenue_cents": 0,
        }
        for day, point in zip(range(4, 8), body["points"][3:], strict=True)
    )

    week = analytics_client.get(
        "/api/v1/analytics/trend",
        params={
            "start": "2026-06-01",
            "end": "2026-06-07",
            "granularity": "week",
            "type_id": 1,
        },
    ).json()
    assert week["points"] == [
        {
            "period": "2026-06-01",
            "order_count": 1,
            "rental_count": 1,
            "revenue_cents": 36000,
        }
    ]
    month = analytics_client.get(
        "/api/v1/analytics/trend",
        params={"start": "2026-05-20", "end": "2026-06-07", "granularity": "month"},
    ).json()
    assert [point["period"] for point in month["points"]] == ["2026-05-01", "2026-06-01"]
    assert month["points"][0]["revenue_cents"] == 24000
    assert month["points"][1]["revenue_cents"] == 126000


def test_category_rank_counts_distinct_orders_and_sorts_by_requested_metric(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get(
        "/api/v1/analytics/category-rank",
        params={
            "start": "2026-06-01",
            "end": "2026-06-07",
            "metric": "rental_count",
            "limit": 2,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == [
        {
            "type_id": 2,
            "type_name": "礼服",
            "order_count": 2,
            "rental_count": 2,
            "revenue_cents": 90000,
        },
        {
            "type_id": 1,
            "type_name": "汉服",
            "order_count": 1,
            "rental_count": 1,
            "revenue_cents": 36000,
        },
    ]


def test_terrain_is_category_by_day_and_fills_zero_cells(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get(
        "/api/v1/analytics/terrain",
        params={"days": 7, "metric": "utilization"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["days"] == [f"2026-06-{day:02d}" for day in range(24, 31)]
    assert body["depths"] == ["汉服", "礼服"]
    assert set(body["metrics"]) == {"rental_count", "revenue_cents", "utilization"}
    assert all(len(matrix) == 2 for matrix in body["metrics"].values())
    assert all(
        len(row) == 7 for matrix in body["metrics"].values() for row in matrix
    )
    assert body["metrics"]["rental_count"][0] == [0, 0, 0, 0, 0, 0, 0]
    assert body["metrics"]["rental_count"][1] == [0, 0, 0, 0, 0, 0, 1]
    assert body["metrics"]["revenue_cents"][1][-1] == 36000
    assert body["metrics"]["utilization"][1][-1] == 0.5


def test_utilization_uses_actual_overlap_and_purchase_date(
    analytics_client: TestClient,
) -> None:
    response = analytics_client.get(
        "/api/v1/analytics/utilization",
        params={"start": "2026-06-01", "end": "2026-06-07", "page_size": 10},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 5
    items = {item["garment_id"]: item for item in body["items"]}
    assert items[2]["rented_days"] == 0
    assert items[4]["rented_days"] == 1
    assert items[4]["utilization"] == pytest.approx(1 / 7, abs=0.000001)
    assert items[1]["rented_days"] == 3
    assert items[3]["rented_days"] == 3
    assert items[5]["available_days"] == 3
    assert all(0 <= item["utilization"] <= 1 for item in body["items"])

    filtered = analytics_client.get(
        "/api/v1/analytics/utilization",
        params={
            "start": "2026-06-01",
            "end": "2026-06-07",
            "type_id": 1,
            "page": 2,
            "page_size": 1,
        },
    ).json()
    assert filtered["total"] == 3
    assert filtered["page"] == 2
    assert len(filtered["items"]) == 1


def test_invalid_ranges_and_terrain_days_use_standard_validation_error(
    analytics_client: TestClient,
) -> None:
    invalid_range = analytics_client.get(
        "/api/v1/analytics/trend",
        params={"start": "2026-06-08", "end": "2026-06-07"},
    )
    invalid_days = analytics_client.get("/api/v1/analytics/terrain", params={"days": 8})

    assert invalid_range.status_code == 422
    assert invalid_range.json()["code"] == "INVALID_DATE_RANGE"
    assert set(invalid_range.json()) == {"code", "message", "details"}
    assert invalid_days.status_code == 422
    assert invalid_days.json()["code"] == "VALIDATION_ERROR"


def test_cache_is_reused_only_within_the_same_data_version(
    database: sessionmaker[Session],
) -> None:
    with database() as session:
        first = get_dashboard_summary(session, start=None, end=None, type_id=None)
        second = get_dashboard_summary(session, start=None, end=None, type_id=None)
        assert second is first
        session.commit()

        with session.begin():
            meta = session.get(SystemMeta, "data_version")
            assert meta is not None
            meta.value = "2"
        third = get_dashboard_summary(session, start=None, end=None, type_id=None)
        assert third is not first
        assert third.revision == 2
