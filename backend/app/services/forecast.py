"""52 周季节朴素法与 Holt-Winters 的确定性滚动回测。

每个回测起点仅使用此前连续 4 周验证；预测区间采用所选模型全部回测残差
(actual - predicted) 的 10%/90% 分位数。不足四个起点时不报告评价指标，
区间改用完整历史中的 52 周季节残差分位数。
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal
import warnings

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from statsmodels.tools.sm_exceptions import ConvergenceWarning
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from backend.app.core.errors import BusinessError
from backend.app.models import Garment, GarmentType, OrderItem, RentalOrder
from backend.app.schemas.analytics import (
    ForecastHistoryPointResponse,
    ForecastPointResponse,
    ForecastResponse,
)
from backend.app.services.analytics import _cached, _data_version, _generated_at

SEASONAL_PERIOD = 52
BACKTEST_HORIZON = 4
BACKTEST_ORIGINS = 4
HOLT_WINTERS_MIN_TRAIN = 104
SEASONAL_NAIVE_MODEL = "Seasonal Naive (52w)"
HOLT_WINTERS_MODEL = "Holt-Winters Additive (Seasonal=52w)"
ModelName = Literal[SEASONAL_NAIVE_MODEL, HOLT_WINTERS_MODEL]
FloatArray = NDArray[np.float64]


class InsufficientHistoryError(ValueError):
    def __init__(self, actual_weeks: int) -> None:
        super().__init__(f"预测至少需要 {SEASONAL_PERIOD} 周历史，当前仅 {actual_weeks} 周")
        self.actual_weeks = actual_weeks
        self.required_weeks = SEASONAL_PERIOD


@dataclass(frozen=True)
class ErrorMetrics:
    mae: float
    smape: float
    residuals: FloatArray


@dataclass(frozen=True)
class BacktestFold:
    train_end: int
    actual: FloatArray
    predictions: dict[str, FloatArray]


@dataclass(frozen=True)
class BacktestResult:
    folds: tuple[BacktestFold, ...]
    metrics: dict[str, ErrorMetrics]


@dataclass(frozen=True)
class ForecastResult:
    model: str
    mae: float | None
    smape: float | None
    predicted: FloatArray
    lower: FloatArray
    upper: FloatArray
    backtest: BacktestResult | None


def _as_array(values: list[int] | tuple[int, ...] | FloatArray) -> FloatArray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("预测输入必须是一维周序列")
    return array


def _seasonal_naive(train: FloatArray, horizon: int) -> FloatArray:
    if len(train) < SEASONAL_PERIOD:
        raise InsufficientHistoryError(len(train))
    seasonal = train[-SEASONAL_PERIOD:]
    repetitions = (horizon + SEASONAL_PERIOD - 1) // SEASONAL_PERIOD
    return np.tile(seasonal, repetitions)[:horizon].copy()


def _holt_winters(train: FloatArray, horizon: int) -> FloatArray:
    if len(train) < HOLT_WINTERS_MIN_TRAIN:
        raise InsufficientHistoryError(len(train))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        fitted = ExponentialSmoothing(
            train,
            trend="add",
            seasonal="add",
            seasonal_periods=SEASONAL_PERIOD,
            initialization_method="estimated",
        ).fit(optimized=True)
    predicted = np.asarray(fitted.forecast(horizon), dtype=np.float64)
    if not np.all(np.isfinite(predicted)):
        raise ValueError("Holt-Winters 产生了非有限预测值")
    return np.maximum(0.0, predicted)


def _predict_model(train: FloatArray, horizon: int, model: ModelName) -> FloatArray:
    if model == SEASONAL_NAIVE_MODEL:
        return _seasonal_naive(train, horizon)
    return _holt_winters(train, horizon)


def _error_metrics(actual: FloatArray, predicted: FloatArray) -> ErrorMetrics:
    residuals = actual - predicted
    denominator = np.abs(actual) + np.abs(predicted)
    ratios = np.divide(
        2.0 * np.abs(residuals),
        denominator,
        out=np.zeros_like(residuals),
        where=denominator > 0,
    )
    return ErrorMetrics(
        mae=float(np.mean(np.abs(residuals))),
        smape=float(np.mean(ratios)),
        residuals=residuals,
    )


def rolling_origins(length: int) -> tuple[int, ...]:
    validation_length = BACKTEST_HORIZON * BACKTEST_ORIGINS
    first_end = length - validation_length
    if first_end < SEASONAL_PERIOD:
        return ()
    return tuple(range(first_end, length, BACKTEST_HORIZON))


def backtest_series(values: list[int] | tuple[int, ...] | FloatArray) -> BacktestResult | None:
    series = _as_array(values)
    origins = rolling_origins(len(series))
    if not origins:
        return None
    models: tuple[ModelName, ...] = (SEASONAL_NAIVE_MODEL,)
    if origins[0] >= HOLT_WINTERS_MIN_TRAIN:
        models = (*models, HOLT_WINTERS_MODEL)
    folds: list[BacktestFold] = []
    for train_end in origins:
        train = series[:train_end]
        actual = series[train_end : train_end + BACKTEST_HORIZON]
        predictions: dict[str, FloatArray] = {}
        for model in models:
            try:
                predictions[model] = _predict_model(train, BACKTEST_HORIZON, model)
            except (ValueError, np.linalg.LinAlgError):
                if model == SEASONAL_NAIVE_MODEL:
                    raise
        folds.append(BacktestFold(train_end, actual, predictions))
    available_models = tuple(
        model for model in models if all(model in fold.predictions for fold in folds)
    )
    metrics: dict[str, ErrorMetrics] = {}
    for model in available_models:
        actual = np.concatenate([fold.actual for fold in folds])
        predicted = np.concatenate([fold.predictions[model] for fold in folds])
        metrics[model] = _error_metrics(actual, predicted)
    return BacktestResult(tuple(folds), metrics)


def _seasonal_residuals(series: FloatArray) -> FloatArray:
    if len(series) == SEASONAL_PERIOD:
        return np.zeros(1, dtype=np.float64)
    return series[SEASONAL_PERIOD:] - series[:-SEASONAL_PERIOD]


def _integer_bounds(
    predicted: FloatArray,
    residuals: FloatArray,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    predicted = np.maximum(0.0, predicted)
    lower_quantile, upper_quantile = np.quantile(residuals, [0.1, 0.9])
    lower = np.maximum(0.0, np.minimum(predicted, predicted + lower_quantile))
    upper = np.maximum(lower, np.maximum(predicted, predicted + upper_quantile))
    predicted_int = np.rint(predicted)
    lower_int = np.floor(lower)
    upper_int = np.ceil(upper)
    return predicted_int, lower_int, upper_int


def forecast_series(
    values: list[int] | tuple[int, ...] | FloatArray,
    *,
    horizon: int = 4,
) -> ForecastResult:
    if not 1 <= horizon <= 12:
        raise ValueError("horizon 必须在 1～12 之间")
    series = _as_array(values)
    if len(series) < SEASONAL_PERIOD:
        raise InsufficientHistoryError(len(series))
    backtest = backtest_series(series)
    selected: ModelName = SEASONAL_NAIVE_MODEL
    mae: float | None = None
    smape: float | None = None
    residuals = _seasonal_residuals(series)
    if backtest is not None and backtest.metrics:
        naive_metrics = backtest.metrics[SEASONAL_NAIVE_MODEL]
        selected_metrics = naive_metrics
        hw_metrics = backtest.metrics.get(HOLT_WINTERS_MODEL)
        if hw_metrics is not None and hw_metrics.smape < naive_metrics.smape:
            selected = HOLT_WINTERS_MODEL
            selected_metrics = hw_metrics
        mae = selected_metrics.mae
        smape = selected_metrics.smape
        residuals = selected_metrics.residuals
    predicted = _predict_model(series, horizon, selected)
    predicted_int, lower_int, upper_int = _integer_bounds(predicted, residuals)
    return ForecastResult(
        model=selected,
        mae=round(mae, 6) if mae is not None else None,
        smape=round(smape, 6) if smape is not None else None,
        predicted=predicted_int,
        lower=lower_int,
        upper=upper_int,
        backtest=backtest,
    )


def _week_start(value: date) -> date:
    return value - timedelta(days=value.weekday())


def _as_date(value: date | str) -> date:
    return date.fromisoformat(value) if isinstance(value, str) else value


def _weekly_history(session: Session, type_id: int) -> tuple[list[date], list[int]]:
    day = func.date(RentalOrder.rented_at)
    rows = session.execute(
        select(day, func.count(OrderItem.order_item_id))
        .select_from(RentalOrder)
        .join(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .join(Garment, Garment.garment_id == OrderItem.garment_id)
        .where(Garment.type_id == type_id)
        .group_by(day)
        .order_by(day)
    ).all()
    if not rows:
        return [], []
    daily = [(_as_date(row[0]), int(row[1])) for row in rows]
    first_week = _week_start(daily[0][0])
    last_week = _week_start(daily[-1][0])
    week_count = (last_week - first_week).days // 7 + 1
    weeks = [first_week + timedelta(weeks=index) for index in range(week_count)]
    week_indexes = {week: index for index, week in enumerate(weeks)}
    counts = [0] * week_count
    for rental_date, count in daily:
        counts[week_indexes[_week_start(rental_date)]] += count
    return weeks, counts


def _build_forecast(
    session: Session,
    *,
    type_id: int,
    horizon: int,
    revision: int,
) -> ForecastResponse:
    garment_type = session.get(GarmentType, type_id)
    if garment_type is None:
        raise BusinessError(
            404,
            "GARMENT_TYPE_NOT_FOUND",
            "服装品类不存在",
            {"type_id": type_id},
        )
    weeks, counts = _weekly_history(session, type_id)
    try:
        result = forecast_series(counts, horizon=horizon)
    except InsufficientHistoryError as exc:
        raise BusinessError(
            422,
            "FORECAST_INSUFFICIENT_HISTORY",
            "该品类历史不足 52 周，无法进行年度季节预测",
            {
                "type_id": type_id,
                "actual_weeks": exc.actual_weeks,
                "required_weeks": exc.required_weeks,
            },
        ) from exc
    available_stock = int(
        session.scalar(
            select(func.count())
            .select_from(Garment)
            .where(Garment.type_id == type_id, Garment.status == "AVAILABLE")
        )
        or 0
    )
    future_weeks = [weeks[-1] + timedelta(weeks=index) for index in range(1, horizon + 1)]
    points = [
        ForecastPointResponse(
            week=week,
            predicted_count=int(predicted),
            lower_count=int(lower),
            upper_count=int(upper),
        )
        for week, predicted, lower, upper in zip(
            future_weeks,
            result.predicted,
            result.lower,
            result.upper,
            strict=True,
        )
    ]
    return ForecastResponse(
        type_id=type_id,
        type_name=garment_type.type_name,
        horizon=horizon,
        model=result.model,
        mae=result.mae,
        smape=result.smape,
        available_stock=available_stock,
        predicted_shortage=max(0, sum(point.upper_count for point in points) - available_stock),
        history=[
            ForecastHistoryPointResponse(week=week, actual_count=count)
            for week, count in zip(weeks, counts, strict=True)
        ],
        points=points,
        revision=revision,
        generated_at=_generated_at(),
    )


def get_forecast(session: Session, *, type_id: int, horizon: int = 4) -> ForecastResponse:
    revision = _data_version(session)
    return _cached(
        session,
        ("forecast", revision, type_id, horizon),
        ForecastResponse,
        lambda: _build_forecast(
            session,
            type_id=type_id,
            horizon=horizon,
            revision=revision,
        ),
    )
