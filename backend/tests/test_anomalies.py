import math
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import Customer, OrderItem, RentalOrder
from backend.app.services.anomalies import detect_anomalies, modified_z_score


def test_mad_detects_spike_and_dip_against_previous_same_weekdays() -> None:
    history = [2, 3, 4, 3, 2, 4, 3, 3]
    baseline, spike_score = modified_z_score(12, history)
    _, dip_score = modified_z_score(0, history)

    assert baseline == 3
    assert spike_score == 0.6745 * (12 - 3) / 0.5
    assert dip_score == 0.6745 * (0 - 3) / 0.5


def test_mad_zero_produces_finite_scores_for_unchanged_spike_and_dip() -> None:
    baseline, unchanged = modified_z_score(3, [3] * 8)
    _, spike = modified_z_score(9, [3] * 8)
    _, dip = modified_z_score(0, [3] * 8)

    assert baseline == 3
    assert unchanged == 0
    assert spike > 3.5
    assert dip < -3.5
    assert all(math.isfinite(score) for score in (unchanged, spike, dip))


def test_daily_detection_excludes_current_day_and_reports_chinese_direction() -> None:
    first_date = date(2024, 1, 1)
    values = [0] * 57
    values[::7] = [3] * 8 + [9]

    items = detect_anomalies(
        values,
        first_date=first_date,
        output_start=first_date + timedelta(weeks=8),
        metric="order_count",
    )

    assert len(items) == 1
    assert items[0].date == date(2024, 2, 26)
    assert items[0].actual == 9
    assert items[0].baseline == 3
    assert "高于" in items[0].reason
    low_values = [0] * 57
    low_values[::7] = [3] * 8 + [0]
    low = detect_anomalies(
        low_values,
        first_date=first_date,
        output_start=first_date + timedelta(weeks=8),
        metric="order_count",
    )
    assert len(low) == 1
    assert "低于" in low[0].reason


def test_anomaly_api_uses_prior_history_and_returns_finite_json(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    first_date = date(2024, 1, 1)
    with database() as session, session.begin():
        session.add(Customer(customer_id=100, customer_name="异常剧团", phone="13800000002"))
        order_id = 1
        for week in range(8):
            for _ in range(3):
                rented_at = datetime.combine(
                    first_date + timedelta(weeks=week), datetime.min.time()
                ).replace(hour=10)
                session.add(
                    RentalOrder(
                        order_id=order_id,
                        order_no=f"ZJ-ANOMALY-{order_id}",
                        customer_id=100,
                        status="COMPLETED",
                        rented_at=rented_at,
                        due_at=rented_at + timedelta(days=1),
                        returned_at=rented_at + timedelta(days=1),
                        total_cents=12000,
                        created_at=rented_at - timedelta(hours=1),
                    )
                )
                session.add(
                    OrderItem(
                        order_item_id=order_id,
                        order_id=order_id,
                        garment_id=1,
                        daily_rent_cents=12000,
                        rental_days=1,
                        subtotal_cents=12000,
                    )
                )
                order_id += 1
        for _ in range(9):
            rented_at = datetime(2024, 2, 26, 10)
            session.add(
                RentalOrder(
                    order_id=order_id,
                    order_no=f"ZJ-ANOMALY-{order_id}",
                    customer_id=100,
                    status="COMPLETED",
                    rented_at=rented_at,
                    due_at=rented_at + timedelta(days=1),
                    returned_at=rented_at + timedelta(days=1),
                    total_cents=12000,
                    created_at=rented_at - timedelta(hours=1),
                )
            )
            session.add(
                OrderItem(
                    order_item_id=order_id,
                    order_id=order_id,
                    garment_id=1,
                    daily_rent_cents=12000,
                    rental_days=1,
                    subtotal_cents=12000,
                )
            )
            order_id += 1

    response = client.get(
        "/api/v1/analytics/anomalies",
        params={"start": "2024-02-26", "end": "2024-02-26", "metric": "order_count"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"metric", "items", "revision", "generated_at"}
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == {"date", "metric", "actual", "baseline", "score", "reason"}
    assert item["date"] == "2024-02-26"
    assert item["actual"] == 9
    assert item["baseline"] == 3
    assert math.isfinite(item["score"])
    assert "高于" in item["reason"]

    first_day = client.get(
        "/api/v1/analytics/anomalies",
        params={"start": "2024-01-01", "end": "2024-01-01"},
    )
    assert first_day.status_code == 200
    assert first_day.json()["items"] == []


def test_anomaly_api_validates_metric_and_date_range(client: TestClient) -> None:
    invalid_metric = client.get("/api/v1/analytics/anomalies", params={"metric": "unknown"})
    invalid_range = client.get(
        "/api/v1/analytics/anomalies",
        params={"start": "2026-06-30", "end": "2026-06-01"},
    )

    assert invalid_metric.status_code == 422
    assert invalid_metric.json()["code"] == "VALIDATION_ERROR"
    assert invalid_range.status_code == 422
    assert invalid_range.json()["code"] == "INVALID_DATE_RANGE"
