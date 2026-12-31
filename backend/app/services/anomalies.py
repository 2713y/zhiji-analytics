import math
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import RentalOrder
from backend.app.schemas.analytics import AnomalyItemResponse, AnomalyResponse, Metric
from backend.app.services.analytics import (
    _cached,
    _daily_order_aggregates,
    _data_version,
    _date_range,
    _generated_at,
)

HISTORY_WEEKS = 8
MIN_HISTORY = 3
SCORE_THRESHOLD = 3.5
ZERO_MAD_SCORE = 1_000_000.0
METRIC_LABELS: dict[Metric, str] = {
    "order_count": "订单量",
    "revenue_cents": "收入（分）",
    "rental_count": "租赁件次",
}


def modified_z_score(actual: int, history: Sequence[int]) -> tuple[float, float]:
    if not history:
        raise ValueError("MAD 基线至少需要一条历史记录")
    baseline = float(median(history))
    mad = float(median(abs(value - baseline) for value in history))
    difference = actual - baseline
    if mad > 0:
        score = 0.6745 * difference / mad
    elif difference == 0:
        score = 0.0
    else:
        mean_deviation = sum(abs(value - baseline) for value in history) / len(history)
        score = (
            0.6745 * difference / mean_deviation
            if mean_deviation > 0
            else math.copysign(ZERO_MAD_SCORE, difference)
        )
    if not math.isfinite(score):
        raise ValueError("MAD 分数必须为有限数值")
    return baseline, score


def detect_anomalies(
    values: Sequence[int],
    *,
    first_date: date,
    output_start: date,
    metric: Metric,
    history_weeks: int = HISTORY_WEEKS,
    min_history: int = MIN_HISTORY,
    threshold: float = SCORE_THRESHOLD,
) -> list[AnomalyItemResponse]:
    items: list[AnomalyItemResponse] = []
    for index, actual in enumerate(values):
        current_date = first_date + timedelta(days=index)
        if current_date < output_start:
            continue
        history = [
            values[history_index]
            for history_index in range(index - 7, max(-1, index - history_weeks * 7 - 1), -7)
            if history_index >= 0
        ]
        if len(history) < min_history:
            continue
        baseline, score = modified_z_score(actual, history)
        if abs(score) < threshold:
            continue
        direction = "高于" if actual > baseline else "低于"
        items.append(
            AnomalyItemResponse(
                date=current_date,
                metric=metric,
                actual=actual,
                baseline=baseline,
                score=round(score, 6),
                reason=(
                    f"实际{METRIC_LABELS[metric]}{actual}{direction}此前同星期基线"
                    f"{baseline:g}，稳健分数为{score:.2f}"
                ),
            )
        )
    return items


def _build_anomalies(
    session: Session,
    *,
    start: date,
    end: date,
    metric: Metric,
    revision: int,
) -> AnomalyResponse:
    first_date = start - timedelta(weeks=HISTORY_WEEKS)
    first_business_at = session.scalar(select(func.min(RentalOrder.rented_at)))
    if first_business_at is not None:
        first_business_date = (
            first_business_at.date()
            if isinstance(first_business_at, datetime)
            else date.fromisoformat(first_business_at)
        )
        first_date = max(first_date, first_business_date)
    metric_index = {"order_count": 1, "rental_count": 2, "revenue_cents": 3}[metric]
    aggregates = {
        row[0]: int(row[metric_index])
        for row in _daily_order_aggregates(session, first_date, end)
    }
    day_count = (end - first_date).days + 1
    days = [first_date + timedelta(days=index) for index in range(day_count)]
    values = [aggregates.get(day, 0) for day in days]
    return AnomalyResponse(
        metric=metric,
        items=detect_anomalies(
            values,
            first_date=first_date,
            output_start=start,
            metric=metric,
        ),
        revision=revision,
        generated_at=_generated_at(),
    )


def get_anomalies(
    session: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    metric: Metric = "order_count",
) -> AnomalyResponse:
    revision = _data_version(session)
    resolved_start, resolved_end = _date_range(session, start, end)
    return _cached(
        session,
        ("anomalies", revision, resolved_start, resolved_end, metric),
        AnomalyResponse,
        lambda: _build_anomalies(
            session,
            start=resolved_start,
            end=resolved_end,
            metric=metric,
            revision=revision,
        ),
    )
