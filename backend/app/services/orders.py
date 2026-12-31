import math
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.models import (
    Customer,
    Garment,
    GarmentType,
    InventoryEvent,
    OrderItem,
    RentalOrder,
    utc_now,
)
from backend.app.schemas.garments import PageResponse
from backend.app.schemas.orders import (
    OrderCreateRequest,
    OrderItemResponse,
    OrderListResponse,
    OrderResponse,
)
from backend.app.services.mutations import MutationService


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _order_values(order: RentalOrder, customer_name: str) -> dict[str, Any]:
    return {
        "order_id": order.order_id,
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "customer_name": customer_name,
        "status": order.status,
        "rented_at": order.rented_at,
        "due_at": order.due_at,
        "returned_at": order.returned_at,
        "total_cents": order.total_cents,
        "created_at": order.created_at,
    }


def _order_with_items(session: Session, order: RentalOrder, customer_name: str) -> OrderResponse:
    rows = session.execute(
        select(OrderItem, Garment.garment_code, GarmentType.type_name)
        .join(Garment, OrderItem.garment_id == Garment.garment_id)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(OrderItem.order_id == order.order_id)
        .order_by(OrderItem.order_item_id)
    ).all()
    items = [
        OrderItemResponse(
            order_item_id=item.order_item_id,
            order_id=item.order_id,
            garment_id=item.garment_id,
            garment_code=garment_code,
            type_name=type_name,
            daily_rent_cents=item.daily_rent_cents,
            rental_days=item.rental_days,
            subtotal_cents=item.subtotal_cents,
        )
        for item, garment_code, type_name in rows
    ]
    return OrderResponse(**_order_values(order, customer_name), items=items)


def list_orders(
    session: Session,
    *,
    keyword: str | None,
    status: str | None,
    start: date | None,
    end: date | None,
    category: str | None,
    page: int,
    page_size: int,
) -> PageResponse[OrderListResponse]:
    conditions: list[ColumnElement[bool]] = []
    if keyword:
        conditions.append(
            or_(
                RentalOrder.order_no.contains(keyword, autoescape=True),
                Customer.customer_name.contains(keyword, autoescape=True),
            )
        )
    if status is not None:
        conditions.append(RentalOrder.status == status)
    if start is not None:
        conditions.append(func.date(RentalOrder.rented_at) >= start)
    if end is not None:
        conditions.append(func.date(RentalOrder.rented_at) <= end)
    if category:
        conditions.append(
            select(OrderItem.order_id)
            .join(Garment, OrderItem.garment_id == Garment.garment_id)
            .join(GarmentType, Garment.type_id == GarmentType.type_id)
            .where(
                OrderItem.order_id == RentalOrder.order_id,
                GarmentType.type_name == category,
            )
            .exists()
        )

    total = session.scalar(
        select(func.count())
        .select_from(RentalOrder)
        .join(Customer, RentalOrder.customer_id == Customer.customer_id)
        .where(*conditions)
    )
    rows = session.execute(
        select(RentalOrder, Customer.customer_name)
        .join(Customer, RentalOrder.customer_id == Customer.customer_id)
        .where(*conditions)
        .order_by(RentalOrder.rented_at.desc(), RentalOrder.order_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [OrderListResponse(**_order_values(order, name)) for order, name in rows]
    return PageResponse(items=items, total=total or 0, page=page, page_size=page_size)


def get_order_detail(session: Session, order_id: int) -> OrderResponse:
    row = session.execute(
        select(RentalOrder, Customer.customer_name)
        .join(Customer, RentalOrder.customer_id == Customer.customer_id)
        .where(RentalOrder.order_id == order_id)
    ).one_or_none()
    if row is None:
        raise BusinessError(
            404,
            "ORDER_NOT_FOUND",
            "订单不存在",
            {"order_id": order_id},
        )
    order, customer_name = row
    return _order_with_items(session, order, customer_name)


def _find_customer(session: Session, payload: OrderCreateRequest) -> Customer:
    customer = session.scalar(
        select(Customer)
        .where(
            or_(
                Customer.phone == payload.phone,
                Customer.customer_name == payload.customer_name,
            )
        )
        .order_by(Customer.customer_id)
        .limit(1)
        .with_for_update()
    )
    if customer is not None:
        return customer
    customer_id = (session.scalar(select(func.max(Customer.customer_id))) or 0) + 1
    customer = Customer(
        customer_id=customer_id,
        customer_name=payload.customer_name,
        phone=payload.phone,
        notes="",
    )
    session.add(customer)
    session.flush()
    return customer


def _lock_garments(
    session: Session,
    garment_ids: list[int],
) -> dict[int, tuple[Garment, GarmentType]]:
    rows = session.execute(
        select(Garment, GarmentType)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(Garment.garment_id.in_(garment_ids))
        .order_by(Garment.garment_id)
        .with_for_update(of=Garment)
    ).all()
    locked = {garment.garment_id: (garment, garment_type) for garment, garment_type in rows}
    missing = [garment_id for garment_id in garment_ids if garment_id not in locked]
    if missing:
        raise BusinessError(
            404,
            "GARMENT_NOT_FOUND",
            "部分服装不存在",
            {"garment_ids": missing},
        )
    conflicts = [
        {
            "garment_id": garment_id,
            "garment_code": locked[garment_id][0].garment_code,
            "status": locked[garment_id][0].status,
        }
        for garment_id in garment_ids
        if locked[garment_id][0].status != "AVAILABLE"
    ]
    if conflicts:
        raise BusinessError(
            409,
            "GARMENT_UNAVAILABLE",
            "部分服装当前不可租",
            {"conflicts": conflicts},
        )
    return locked


def _insert_order(session: Session, payload: OrderCreateRequest) -> OrderResponse:
    locked = _lock_garments(session, payload.garment_ids)
    customer = _find_customer(session, payload)
    rental_days = max(
        1,
        min(14, math.ceil((payload.due_at - payload.rented_at).total_seconds() / 86400)),
    )
    total_cents = sum(
        locked[garment_id][1].daily_rent_cents for garment_id in payload.garment_ids
    ) * rental_days
    order_id = (session.scalar(select(func.max(RentalOrder.order_id))) or 0) + 1
    order_no = f"ZJ{payload.rented_at:%Y%m%d}{order_id:06d}"
    order = RentalOrder(
        order_id=order_id,
        order_no=order_no,
        customer_id=customer.customer_id,
        status="ACTIVE",
        rented_at=_utc(payload.rented_at),
        due_at=_utc(payload.due_at),
        returned_at=None,
        total_cents=total_cents,
        created_at=min(utc_now(), _utc(payload.rented_at)),
    )
    session.add(order)
    session.flush()

    next_item_id = (session.scalar(select(func.max(OrderItem.order_item_id))) or 0) + 1
    next_event_id = (session.scalar(select(func.max(InventoryEvent.event_id))) or 0) + 1
    for garment_id in payload.garment_ids:
        garment, garment_type = locked[garment_id]
        daily_rent_cents = garment_type.daily_rent_cents
        subtotal_cents = daily_rent_cents * rental_days
        session.add(
            OrderItem(
                order_item_id=next_item_id,
                order_id=order_id,
                garment_id=garment_id,
                daily_rent_cents=daily_rent_cents,
                rental_days=rental_days,
                subtotal_cents=subtotal_cents,
            )
        )
        next_item_id += 1
        garment.status = "RENTED"
        session.add(
            InventoryEvent(
                event_id=next_event_id,
                garment_id=garment_id,
                order_id=order_id,
                event_type="CHECK_OUT",
                occurred_at=_utc(payload.rented_at),
                detail_json={"order_no": order_no},
            )
        )
        next_event_id += 1
    order.total_cents = total_cents
    session.flush()
    return _order_with_items(session, order, customer.customer_name)


def create_order(session: Session, payload: OrderCreateRequest) -> OrderResponse:
    try:
        result = MutationService(session).run(lambda db: _insert_order(db, payload))
    except IntegrityError as exc:
        raise BusinessError(409, "ORDER_CONFLICT", "订单编号冲突，请重试") from exc
    return result.value
