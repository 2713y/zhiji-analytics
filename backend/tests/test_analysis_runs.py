from datetime import datetime, timedelta
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import AnalysisRun, Customer, OrderItem, RentalOrder
from backend.app.services import analysis_runs as analysis_run_service
from backend.app.services.analysis_runs import run_all_analysis


def seed_complete_analysis_history(database: sessionmaker[Session]) -> None:
    with database() as session, session.begin():
        session.add(Customer(customer_id=100, customer_name="运行剧团", phone="13800000003"))
        start = datetime(2025, 1, 6, 10)
        for index in range(52):
            rented_at = start + timedelta(weeks=index)
            order_id = index + 1
            session.add(
                RentalOrder(
                    order_id=order_id,
                    order_no=f"ZJ-RUN-{order_id}",
                    customer_id=100,
                    status="COMPLETED",
                    rented_at=rented_at,
                    due_at=rented_at + timedelta(days=1),
                    returned_at=rented_at + timedelta(days=1),
                    total_cents=30000,
                    created_at=rented_at - timedelta(hours=1),
                )
            )
            for item_index, garment_id in enumerate((1, 3), start=1):
                session.add(
                    OrderItem(
                        order_item_id=order_id * 10 + item_index,
                        order_id=order_id,
                        garment_id=garment_id,
                        daily_rent_cents=12000 if garment_id == 1 else 18000,
                        rental_days=1,
                        subtotal_cents=12000 if garment_id == 1 else 18000,
                    )
                )


def test_run_all_completes_real_analysis_and_exposes_frontend_status(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    seed_complete_analysis_history(database)

    result = run_all_analysis(1, session_factory=database)

    assert result.status == "COMPLETED"
    assert result.finished_at is not None
    assert result.finished_at >= result.started_at
    with database() as session:
        run = session.get(AnalysisRun, result.run_id)
        assert run is not None
        assert run.algorithm == "all"
        assert run.params_json["forecast"] == {"horizon": 4}
        assert run.metrics_json["forecast_count"] == 2
        assert run.metrics_json["association_rule_count"] == 2
        assert run.metrics_json["elapsed_ms"] >= run.metrics_json["forecast_elapsed_ms"]
        assert run.error_message is None
    response = client.get(f"/api/v1/analysis-runs/{result.run_id}")
    assert response.status_code == 200
    assert set(response.json()) == {"run_id", "status", "revision", "started_at", "finished_at"}
    assert response.json()["status"] == "COMPLETED"
    assert response.json()["started_at"].endswith("Z")
    assert response.json()["finished_at"].endswith("Z")


def test_run_all_persists_failure_and_unknown_run_is_404(
    client: TestClient,
    database: sessionmaker[Session],
) -> None:
    result = run_all_analysis(1, session_factory=database)

    assert result.status == "FAILED"
    assert result.finished_at is not None
    with database() as session:
        run = session.get(AnalysisRun, result.run_id)
        assert run is not None
        assert "FORECAST_INSUFFICIENT_HISTORY" in run.error_message
        assert run.metrics_json["elapsed_ms"] >= 0
    missing = client.get("/api/v1/analysis-runs/99999")
    assert missing.status_code == 404
    assert missing.json()["code"] == "ANALYSIS_RUN_NOT_FOUND"


def test_same_revision_concurrent_calls_share_one_run(
    database: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_complete_analysis_history(database)
    forecast_started = Event()
    release_forecast = Event()
    original_get_forecast = analysis_run_service.get_forecast

    def paused_forecast(*args: object, **kwargs: object) -> object:
        forecast_started.set()
        assert release_forecast.wait(timeout=10)
        return original_get_forecast(*args, **kwargs)

    monkeypatch.setattr(analysis_run_service, "get_forecast", paused_forecast)
    results = []
    errors = []

    def execute() -> None:
        try:
            results.append(run_all_analysis(1, session_factory=database))
        except Exception as exc:
            errors.append(exc)

    first = Thread(target=execute)
    second = Thread(target=execute)
    first.start()
    assert forecast_started.wait(timeout=10)
    second.start()
    assert second.is_alive()
    with database() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 1
        assert session.scalar(select(AnalysisRun.status)) == "RUNNING"
    release_forecast.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert not first.is_alive()
    assert not second.is_alive()
    assert errors == []
    assert len(results) == 2
    assert results[0].run_id == results[1].run_id
    assert results[0].status == results[1].status == "COMPLETED"
    with database() as session:
        assert session.scalar(select(func.count()).select_from(AnalysisRun)) == 1
