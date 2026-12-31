from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

AssistantIntent = Literal[
    "overview",
    "trend",
    "category_rank",
    "utilization",
    "inventory",
    "forecast",
    "anomalies",
    "associations",
    "order_search",
]
AssistantChartType = Literal["line", "bar", "table", "none"]
ChartCell = str | int | float


class AssistantQueryRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class LLMFilterParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date | None = None
    end: date | None = None
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    type_id: int | None = Field(default=None, gt=0)
    metric: Literal["order_count", "revenue_cents", "rental_count"] | None = None
    granularity: Literal["day", "week", "month"] | None = None
    horizon: int | None = Field(default=None, ge=1, le=12)
    keyword: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    status: Literal[
        "COMPLETED",
        "ACTIVE",
        "OVERDUE",
        "PENDING",
        "AVAILABLE",
        "RENTED",
        "CLEANING",
        "MAINTENANCE",
        "RETIRED",
    ] | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    min_support: float | None = Field(default=None, ge=0, le=1)
    min_confidence: float | None = Field(default=None, ge=0, le=1)


class LLMRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: AssistantIntent
    filters: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0, le=1)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]

    @field_validator("filters", mode="before")
    @classmethod
    def validate_filters(cls, value: Any) -> dict[str, Any]:
        params = LLMFilterParams.model_validate(value)
        return params.model_dump(mode="json", exclude_none=True)


class AssistantChartSeries(BaseModel):
    name: str
    data: list[int | float]


class AssistantChartColumn(BaseModel):
    key: str
    label: str


class AssistantKPI(BaseModel):
    label: str
    value: str


class AssistantChartData(BaseModel):
    labels: list[str] | None = None
    series: list[AssistantChartSeries] | None = None
    columns: list[AssistantChartColumn] | None = None
    rows: list[dict[str, ChartCell]] | None = None
    kpis: list[AssistantKPI] | None = None
    suggestions: list[str] | None = None


class AssistantTrace(BaseModel):
    reason: str
    confidence: float = Field(ge=0, le=1)
    elapsed_ms: int = Field(ge=0)
    fallback: bool


class AssistantResponse(BaseModel):
    answer: str
    intent: str
    filters: dict[str, Any]
    chart_type: AssistantChartType
    chart_data: AssistantChartData | None
    trace: AssistantTrace
    revision: int
