from datetime import date, datetime, timezone
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

GarmentSize = Literal["XS", "S", "M", "L", "XL", "XXL", "FREE"]
GarmentStatus = Literal["PENDING", "AVAILABLE", "RENTED", "CLEANING", "MAINTENANCE", "RETIRED"]
InventoryEventType = Literal[
    "STOCK_IN",
    "CHECK_OUT",
    "RETURN",
    "CLEAN",
    "CLEAN_DONE",
    "MAINTENANCE",
    "MAINTENANCE_DONE",
    "RETIRE",
]
ItemT = TypeVar("ItemT")


def ensure_timezone(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value


ApiDateTime = Annotated[datetime, AfterValidator(ensure_timezone)]


class PageResponse(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    total: int
    page: int
    page_size: int


class GarmentTypeResponse(BaseModel):
    type_id: int
    type_code: str
    type_name: str
    style: str
    daily_rent_cents: int
    deposit_cents: int


class GarmentResponse(BaseModel):
    garment_id: int
    garment_code: str
    public_id: str
    type_id: int
    type_name: str
    size: GarmentSize
    color: str
    status: GarmentStatus
    purchase_date: date
    created_at: ApiDateTime


class GarmentCreateRequest(BaseModel):
    type_id: int = Field(gt=0)
    size: GarmentSize
    color: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    purchase_date: date


class InventoryEventResponse(BaseModel):
    event_id: int
    garment_id: int
    order_id: int | None
    event_type: InventoryEventType
    occurred_at: ApiDateTime
    detail_json: dict[str, Any]


class GarmentLabelRequest(BaseModel):
    garment_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1)


class GarmentLabel(BaseModel):
    garment_id: int
    garment_code: str
    qr_payload: str
    qr_data_url: str


class GarmentLabelResponse(BaseModel):
    items: list[GarmentLabel]
