from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from backend.app.core.auth import require_role
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.core.ratelimit import write_rate_limit
from backend.app.schemas.garments import (
    GarmentCreateRequest,
    GarmentLabelRequest,
    GarmentLabelResponse,
    GarmentResponse,
    GarmentSize,
    GarmentStatus,
    GarmentTypeResponse,
    InventoryEventResponse,
    PageResponse,
)
from backend.app.services.garments import (
    create_garment,
    get_garment_history,
    get_garment_labels,
    list_garment_types,
    list_garments,
)

router = APIRouter(prefix="/api/v1", tags=["garments"])
Database = Annotated[Session, Depends(get_db)]


@router.get("/garments", response_model=PageResponse[GarmentResponse])
def garments_list(
    db: Database,
    keyword: Annotated[str | None, Query(max_length=100)] = None,
    type_id: Annotated[int | None, Query(gt=0)] = None,
    size: GarmentSize | None = None,
    status: GarmentStatus | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PageResponse[GarmentResponse]:
    return list_garments(
        db,
        keyword=keyword,
        type_id=type_id,
        size=size,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/garments",
    response_model=GarmentResponse,
    status_code=201,
    dependencies=[Depends(write_rate_limit), Depends(require_role("manager"))],
)
def garment_create(db: Database, payload: GarmentCreateRequest) -> GarmentResponse:
    return create_garment(db, payload)


@router.post("/garments/labels", response_model=GarmentLabelResponse)
def garment_labels(db: Database, payload: GarmentLabelRequest) -> GarmentLabelResponse:
    secret = get_settings().qr_secret.get_secret_value()
    return get_garment_labels(db, payload.garment_ids, secret)


@router.get("/garments/{garment_id}/history", response_model=list[InventoryEventResponse])
def garment_history(
    db: Database,
    garment_id: Annotated[int, Path(gt=0)],
) -> list[InventoryEventResponse]:
    return get_garment_history(db, garment_id)


@router.get("/garment-types", response_model=list[GarmentTypeResponse])
def garment_types_list(db: Database) -> list[GarmentTypeResponse]:
    return list_garment_types(db)
