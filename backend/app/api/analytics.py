from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BeforeValidator
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.schemas.analytics import (
    AnomalyResponse,
    AssociationResponse,
    CategoryRankResponse,
    ForecastResponse,
    Granularity,
    Metric,
    TerrainMetric,
    TerrainResponse,
    TrendResponse,
    UtilizationResponse,
)
from backend.app.services.analytics import (
    get_category_rank,
    get_terrain,
    get_trend,
    get_utilization,
)
from backend.app.services.anomalies import get_anomalies
from backend.app.services.associations import get_associations
from backend.app.services.forecast import get_forecast

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])
Database = Annotated[Session, Depends(get_db)]
TypeId = Annotated[int | None, Query(gt=0)]
TerrainDays = Annotated[Literal[7, 14, 30], BeforeValidator(int)]


@router.get("/trend", response_model=TrendResponse)
def analytics_trend(
    db: Database,
    start: date | None = None,
    end: date | None = None,
    granularity: Granularity = "day",
    metric: Metric = "revenue_cents",
    type_id: TypeId = None,
) -> TrendResponse:
    return get_trend(
        db,
        start=start,
        end=end,
        granularity=granularity,
        metric=metric,
        type_id=type_id,
    )


@router.get("/category-rank", response_model=CategoryRankResponse)
def analytics_category_rank(
    db: Database,
    start: date | None = None,
    end: date | None = None,
    metric: Metric = "rental_count",
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> CategoryRankResponse:
    return get_category_rank(db, start=start, end=end, metric=metric, limit=limit)


@router.get("/terrain", response_model=TerrainResponse)
def analytics_terrain(
    db: Database,
    days: TerrainDays = 7,
    metric: TerrainMetric = "rental_count",
) -> TerrainResponse:
    return get_terrain(db, days=days, metric=metric)


@router.get("/utilization", response_model=UtilizationResponse)
def analytics_utilization(
    db: Database,
    start: date | None = None,
    end: date | None = None,
    type_id: TypeId = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
) -> UtilizationResponse:
    return get_utilization(
        db,
        start=start,
        end=end,
        type_id=type_id,
        page=page,
        page_size=page_size,
    )


@router.get("/forecast", response_model=ForecastResponse)
def analytics_forecast(
    db: Database,
    type_id: Annotated[int, Query(gt=0)] = 1,
    horizon: Annotated[int, Query(ge=1, le=12)] = 4,
) -> ForecastResponse:
    return get_forecast(db, type_id=type_id, horizon=horizon)


@router.get("/associations", response_model=AssociationResponse)
def analytics_associations(
    db: Database,
    min_support: Annotated[float, Query(ge=0, le=1)] = 0.02,
    min_confidence: Annotated[float, Query(ge=0, le=1)] = 0.3,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AssociationResponse:
    return get_associations(
        db,
        min_support=min_support,
        min_confidence=min_confidence,
        limit=limit,
    )


@router.get("/anomalies", response_model=AnomalyResponse)
def analytics_anomalies(
    db: Database,
    start: date | None = None,
    end: date | None = None,
    metric: Metric = "order_count",
) -> AnomalyResponse:
    return get_anomalies(db, start=start, end=end, metric=metric)
