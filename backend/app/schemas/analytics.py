from datetime import date
from typing import Literal

from pydantic import BaseModel

from backend.app.schemas.garments import ApiDateTime, GarmentStatus, PageResponse

Metric = Literal["order_count", "revenue_cents", "rental_count"]
Granularity = Literal["day", "week", "month"]
TerrainMetric = Literal["rental_count", "revenue_cents", "utilization"]


class RevisionResponse(BaseModel):
    revision: int
    generated_at: ApiDateTime


class DashboardSummaryResponse(RevisionResponse):
    start: date
    end: date
    order_count: int
    rental_count: int
    revenue_cents: int
    average_order_cents: int
    available_garments: int
    active_rentals: int
    overdue_orders: int
    status_distribution: dict[GarmentStatus, int]


class TrendPointResponse(BaseModel):
    period: str
    order_count: int
    rental_count: int
    revenue_cents: int


class TrendResponse(RevisionResponse):
    start: date
    end: date
    granularity: Granularity
    metric: Metric
    points: list[TrendPointResponse]


class CategoryRankItemResponse(BaseModel):
    type_id: int
    type_name: str
    order_count: int
    rental_count: int
    revenue_cents: int


class CategoryRankResponse(RevisionResponse):
    start: date
    end: date
    metric: Metric
    items: list[CategoryRankItemResponse]


class TerrainResponse(RevisionResponse):
    days: list[date]
    depths: list[str]
    metrics: dict[TerrainMetric, list[list[float | int]]]


class UtilizationItemResponse(BaseModel):
    garment_id: int
    garment_code: str
    type_name: str
    rented_days: int
    available_days: int
    utilization: float


class UtilizationResponse(PageResponse[UtilizationItemResponse]):
    pass


class ForecastHistoryPointResponse(BaseModel):
    week: date
    actual_count: int


class ForecastPointResponse(BaseModel):
    week: date
    predicted_count: int
    lower_count: int
    upper_count: int


class ForecastResponse(RevisionResponse):
    type_id: int
    type_name: str
    horizon: int
    model: str
    mae: float | None
    smape: float | None
    available_stock: int
    predicted_shortage: int
    history: list[ForecastHistoryPointResponse]
    points: list[ForecastPointResponse]


class AssociationRuleResponse(BaseModel):
    antecedents: list[str]
    consequents: list[str]
    support: float
    confidence: float
    lift: float


class AssociationResponse(RevisionResponse):
    min_support: float
    min_confidence: float
    items: list[AssociationRuleResponse]


class AnomalyItemResponse(BaseModel):
    date: date
    metric: Metric
    actual: int
    baseline: float
    score: float
    reason: str


class AnomalyResponse(RevisionResponse):
    metric: Metric
    items: list[AnomalyItemResponse]


class AnalysisRunStatusResponse(BaseModel):
    run_id: int
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    revision: int
    started_at: ApiDateTime
    finished_at: ApiDateTime | None
