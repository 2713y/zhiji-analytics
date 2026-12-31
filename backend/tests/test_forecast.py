from datetime import date, datetime, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import Customer, OrderItem, RentalOrder, SystemMeta
from backend.app.services.forecast import (
    HOLT_WINTERS_MODEL,
    SEASONAL_NAIVE_MODEL,
    InsufficientHistoryError,
    _error_metrics,
    backtest_series,
    forecast_series,
    get_forecast,
)


@pytest.fixture
def forecast_client(
    client: TestClient,
    database: sessionmaker[Session],
) -> TestClient:
    start = date(2025, 1, 6)
    with database() as session, session.begin():
        session.add(
            Customer(customer_id=100, customer_name="预测剧团", phone="13900000000", notes="")
        )
        for index in range(60):
            if index in {10, 20}:
                continue
            rented_at = datetime.combine(start + timedelta(weeks=index), datetime.min.time())
            rented_at = rented_at.replace(hour=10)
            order_id = 1000 + index
            session.add(
                RentalOrder(
                    order_id=order_id,
                    order_no=f"ZJ-FORECAST-{index:03d}",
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
    return client


def test_repeated_annual_seasonality_has_zero_backtest_error() -> None:
    pattern = [20 + (index % 13) * 2 + (5 if index % 7 == 0 else 0) for index in range(52)]
    values = pattern * 3

    result = forecast_series(values, horizon=4)

    assert result.model == SEASONAL_NAIVE_MODEL
    assert result.mae == 0
    assert result.smape == 0
    assert result.backtest is not None
    assert len(result.backtest.folds) == 4
    assert HOLT_WINTERS_MODEL in result.backtest.metrics
    assert result.predicted.tolist() == pattern[:4]
    assert result.lower.tolist() == pattern[:4]
    assert result.upper.tolist() == pattern[:4]


def test_rolling_backtest_uses_only_chronological_training_prefixes() -> None:
    values = [10 + index % 52 + index // 52 for index in range(120)]

    result = backtest_series(values)

    assert result is not None
    assert [fold.train_end for fold in result.folds] == [104, 108, 112, 116]
    for fold in result.folds:
        assert fold.actual.tolist() == values[fold.train_end : fold.train_end + 4]
        expected = values[fold.train_end - 52 : fold.train_end - 48]
        assert fold.predictions[SEASONAL_NAIVE_MODEL].tolist() == expected
        assert fold.train_end - 52 >= 0
        assert fold.train_end + 4 <= len(values)


def test_short_seasonal_history_returns_naive_without_fake_metrics() -> None:
    values = list(range(1, 53))

    result = forecast_series(values, horizon=12)

    assert result.model == SEASONAL_NAIVE_MODEL
    assert result.mae is None
    assert result.smape is None
    assert result.backtest is None
    assert result.predicted.tolist() == values[:12]
    assert result.lower.tolist() == values[:12]
    assert result.upper.tolist() == values[:12]


def test_under_one_season_is_rejected() -> None:
    with pytest.raises(InsufficientHistoryError) as caught:
        forecast_series([1] * 51)

    assert caught.value.actual_weeks == 51
    assert caught.value.required_weeks == 52


def test_smape_is_a_ratio_and_handles_zero_pairs() -> None:
    metrics = _error_metrics(
        np.asarray([0.0, 10.0]),
        np.asarray([0.0, 8.0]),
    )

    assert metrics.mae == 1
    assert metrics.smape == pytest.approx(1 / 9)


def test_forecast_api_returns_continuous_history_bounds_and_shortage(
    forecast_client: TestClient,
) -> None:
    response = forecast_client.get("/api/v1/analytics/forecast", params={"type_id": 1})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "type_id",
        "type_name",
        "horizon",
        "model",
        "mae",
        "smape",
        "available_stock",
        "predicted_shortage",
        "history",
        "points",
        "revision",
        "generated_at",
    }
    assert body["type_id"] == 1
    assert body["type_name"] == "汉服"
    assert body["horizon"] == 4
    assert body["model"] == SEASONAL_NAIVE_MODEL
    assert body["mae"] is None
    assert body["smape"] is None
    assert len(body["history"]) == 60
    assert body["history"][0] == {"week": "2025-01-06", "actual_count": 1}
    assert body["history"][10]["actual_count"] == 0
    assert body["history"][20]["actual_count"] == 0
    for previous, current in zip(body["history"], body["history"][1:], strict=False):
        assert date.fromisoformat(current["week"]) - date.fromisoformat(previous["week"]) == timedelta(
            days=7
        )
    assert body["available_stock"] == 1
    assert len(body["points"]) == 4
    assert [point["predicted_count"] for point in body["points"]] == [
        body["history"][index]["actual_count"] for index in range(8, 12)
    ]
    for point in body["points"]:
        assert set(point) == {"week", "predicted_count", "lower_count", "upper_count"}
        assert 0 <= point["lower_count"] <= point["predicted_count"] <= point["upper_count"]
        assert all(isinstance(point[key], int) for key in point if key != "week")
    assert body["predicted_shortage"] == max(
        0,
        sum(point["upper_count"] for point in body["points"]) - body["available_stock"],
    )
    assert body["revision"] == 1
    assert body["generated_at"].endswith("Z")


def test_forecast_validates_horizon_and_missing_history(
    forecast_client: TestClient,
) -> None:
    invalid_low = forecast_client.get("/api/v1/analytics/forecast", params={"horizon": 0})
    invalid_high = forecast_client.get("/api/v1/analytics/forecast", params={"horizon": 13})
    missing_type = forecast_client.get("/api/v1/analytics/forecast", params={"type_id": 999})
    no_orders = forecast_client.get("/api/v1/analytics/forecast", params={"type_id": 2})
    twelve_weeks = forecast_client.get(
        "/api/v1/analytics/forecast",
        params={"type_id": 1, "horizon": 12},
    )

    for response in (invalid_low, invalid_high):
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"
    assert missing_type.status_code == 404
    assert missing_type.json()["code"] == "GARMENT_TYPE_NOT_FOUND"
    assert no_orders.status_code == 422
    assert no_orders.json() == {
        "code": "FORECAST_INSUFFICIENT_HISTORY",
        "message": "该品类历史不足 52 周，无法进行年度季节预测",
        "details": {"type_id": 2, "actual_weeks": 0, "required_weeks": 52},
    }
    assert twelve_weeks.status_code == 200
    assert len(twelve_weeks.json()["points"]) == 12


def test_forecast_cache_uses_data_version_type_and_horizon(
    forecast_client: TestClient,
    database: sessionmaker[Session],
) -> None:
    with database() as session:
        first = get_forecast(session, type_id=1, horizon=4)
        assert get_forecast(session, type_id=1, horizon=4) is first
        assert get_forecast(session, type_id=1, horizon=5) is not first
        session.commit()

        with session.begin():
            meta = session.get(SystemMeta, "data_version")
            assert meta is not None
            meta.value = "2"
        revised = get_forecast(session, type_id=1, horizon=4)
        assert revised is not first
        assert revised.revision == 2
