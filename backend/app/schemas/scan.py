from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from backend.app.schemas.garments import ApiDateTime, GarmentStatus

ScanAction = Literal[
    "STOCK_IN",
    "CHECK_OUT",
    "RETURN",
    "CLEAN",
    "CLEAN_DONE",
    "MAINTENANCE",
    "RETIRE",
]


class ScanEventRequest(BaseModel):
    event_id: UUID
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    action: ScanAction
    order_id: int | None = Field(default=None, gt=0)
    occurred_at: ApiDateTime


class ScanEventResponse(BaseModel):
    event_id: str
    duplicate: bool
    garment_id: int
    garment_code: str
    action: ScanAction
    status: GarmentStatus
    order_id: int | None
    revision: int
    processed_at: ApiDateTime
    message: str
