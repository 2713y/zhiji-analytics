from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from backend.app.core.auth import require_role
from backend.app.core.database import get_db
from backend.app.core.ratelimit import write_rate_limit
from backend.app.schemas.garments import PageResponse
from backend.app.schemas.orders import (
    OrderCreateRequest,
    OrderListResponse,
    OrderResponse,
    OrderStatus,
)
from backend.app.services.orders import create_order, get_order_detail, list_orders

router = APIRouter(prefix="/api/v1", tags=["orders"])
Database = Annotated[Session, Depends(get_db)]


@router.get("/orders", response_model=PageResponse[OrderListResponse])
def orders_list(
    db: Database,
    keyword: Annotated[str | None, Query(max_length=100)] = None,
    status: OrderStatus | None = None,
    start: date | None = None,
    end: date | None = None,
    category: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PageResponse[OrderListResponse]:
    return list_orders(
        db,
        keyword=keyword,
        status=status,
        start=start,
        end=end,
        category=category,
        page=page,
        page_size=page_size,
    )


@router.get("/orders/{order_id}", response_model=OrderResponse)
def order_detail(
    db: Database,
    order_id: Annotated[int, Path(gt=0)],
) -> OrderResponse:
    return get_order_detail(db, order_id)


@router.post(
    "/orders",
    response_model=OrderResponse,
    status_code=201,
    dependencies=[Depends(write_rate_limit), Depends(require_role("staff"))],
)
def order_create(db: Database, payload: OrderCreateRequest) -> OrderResponse:
    return create_order(db, payload)
