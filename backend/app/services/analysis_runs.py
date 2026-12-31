from threading import Condition
from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.database import SessionLocal
from backend.app.core.errors import BusinessError
from backend.app.models import AnalysisRun, GarmentType, utc_now
from backend.app.schemas.analytics import AnalysisRunStatusResponse, Metric
from backend.app.services.anomalies import get_anomalies
from backend.app.services.associations import get_associations
from backend.app.services.forecast import get_forecast

ALGORITHMS = ("forecast", "associations", "anomalies")
METRICS: tuple[Metric, ...] = ("order_count", "revenue_cents", "rental_count")
_RUN_CONDITION = Condition()
_ACTIVE_RUNS: dict[int, int] = {}


def _status(run: AnalysisRun) -> AnalysisRunStatusResponse:
    return AnalysisRunStatusResponse(
        run_id=run.run_id,
        status=run.status,
        revision=run.revision,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def get_analysis_run(session: Session, run_id: int) -> AnalysisRunStatusResponse:
    run = session.get(AnalysisRun, run_id)
    if run is None:
        raise BusinessError(
            404,
            "ANALYSIS_RUN_NOT_FOUND",
            "分析运行记录不存在",
            {"run_id": run_id},
        )
    return _status(run)


def _create_run(factory: sessionmaker[Session], revision: int) -> int:
    with factory() as session, session.begin():
        run = AnalysisRun(
            algorithm="all",
            revision=revision,
            status="PENDING",
            params_json={
                "forecast": {"horizon": 4},
                "associations": {"min_support": 0.02, "min_confidence": 0.3, "limit": 20},
                "anomalies": {"metrics": list(METRICS), "history_weeks": 8, "threshold": 3.5},
            },
            metrics_json={},
            result_json={},
            started_at=utc_now(),
        )
        session.add(run)
        session.flush()
        return run.run_id


def _mark_running(session: Session, run_id: int) -> None:
    with session.begin():
        run = session.get(AnalysisRun, run_id)
        if run is None:
            raise RuntimeError(f"分析运行记录 {run_id} 不存在")
        run.status = "RUNNING"


def run_all_analysis(
    revision: int,
    *,
    session_factory: sessionmaker[Session] | None = None,
) -> AnalysisRunStatusResponse:
    if revision < 0:
        raise ValueError("revision 不能为负数")
    factory = session_factory or SessionLocal
    with _RUN_CONDITION:
        while True:
            active_run_id = _ACTIVE_RUNS.get(revision)
            if active_run_id is not None:
                while revision in _ACTIVE_RUNS:
                    _RUN_CONDITION.wait()
                with factory() as session:
                    return get_analysis_run(session, active_run_id)
            if _ACTIVE_RUNS:
                _RUN_CONDITION.wait()
                continue
            run_id = _create_run(factory, revision)
            _ACTIVE_RUNS[revision] = run_id
            break

    started = perf_counter()
    try:
        with factory() as session:
            _mark_running(session, run_id)
            forecast_started = perf_counter()
            type_ids = list(session.scalars(select(GarmentType.type_id).order_by(GarmentType.type_id)))
            forecasts = [get_forecast(session, type_id=type_id, horizon=4) for type_id in type_ids]
            forecast_ms = (perf_counter() - forecast_started) * 1000

            association_started = perf_counter()
            associations = get_associations(session)
            association_ms = (perf_counter() - association_started) * 1000

            anomaly_started = perf_counter()
            anomalies = {metric: get_anomalies(session, metric=metric) for metric in METRICS}
            anomaly_ms = (perf_counter() - anomaly_started) * 1000
            elapsed_ms = (perf_counter() - started) * 1000
            session.commit()
            with session.begin():
                run = session.get(AnalysisRun, run_id)
                if run is None:
                    raise RuntimeError(f"分析运行记录 {run_id} 不存在")
                run.status = "COMPLETED"
                run.finished_at = utc_now()
                run.metrics_json = {
                    "elapsed_ms": round(elapsed_ms, 3),
                    "forecast_elapsed_ms": round(forecast_ms, 3),
                    "associations_elapsed_ms": round(association_ms, 3),
                    "anomalies_elapsed_ms": round(anomaly_ms, 3),
                    "forecast_count": len(forecasts),
                    "association_rule_count": len(associations.items),
                    "anomaly_count": sum(len(response.items) for response in anomalies.values()),
                }
                run.result_json = {
                    "algorithms": list(ALGORITHMS),
                    "forecasts": [
                        {
                            "type_id": forecast.type_id,
                            "model": forecast.model,
                            "predicted_shortage": forecast.predicted_shortage,
                        }
                        for forecast in forecasts
                    ],
                    "association_rule_count": len(associations.items),
                    "anomaly_counts": {
                        metric: len(response.items) for metric, response in anomalies.items()
                    },
                }
            return get_analysis_run(session, run_id)
    except Exception as exc:
        with factory() as session:
            session.rollback()
            with session.begin():
                run = session.get(AnalysisRun, run_id)
                if run is not None:
                    run.status = "FAILED"
                    run.finished_at = utc_now()
                    error_code = f"{exc.code}: " if isinstance(exc, BusinessError) else ""
                    run.error_message = f"{error_code}{type(exc).__name__}: {exc}"
                    run.metrics_json = {"elapsed_ms": round((perf_counter() - started) * 1000, 3)}
            if run is not None:
                return _status(run)
        raise
    finally:
        with _RUN_CONDITION:
            _ACTIVE_RUNS.pop(revision, None)
            _RUN_CONDITION.notify_all()
