import math
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.core.events import EventBus, event_bus
from backend.app.core.qr import verify_qr_payload
from backend.app.models import (
    Garment,
    GarmentType,
    InventoryEvent,
    OrderItem,
    RentalOrder,
    ScanEvent,
    SystemMeta,
    utc_now,
)
from backend.app.schemas.scan import ScanEventRequest, ScanEventResponse

ALLOWED_ACTIONS = {
    "PENDING": ["STOCK_IN", "RETIRE"],
    "AVAILABLE": ["CHECK_OUT", "MAINTENANCE", "RETIRE"],
    "RENTED": ["RETURN"],
    "CLEANING": ["CLEAN", "CLEAN_DONE", "MAINTENANCE", "RETIRE"],
    "MAINTENANCE": ["RETIRE"],
    "RETIRED": ["RETIRE"],
}
TARGET_STATUS = {
    "STOCK_IN": "AVAILABLE",
    "CHECK_OUT": "RENTED",
    "RETURN": "CLEANING",
    "CLEAN": "CLEANING",
    "CLEAN_DONE": "AVAILABLE",
    "MAINTENANCE": "MAINTENANCE",
    "RETIRE": "RETIRED",
}
SUCCESS_MESSAGES = {
    "STOCK_IN": "入库成功，服装已可出租",
    "CHECK_OUT": "出租成功，服装已加入订单",
    "RETURN": "归还成功，服装已进入洗护",
    "CLEAN": "送洗事件已记录",
    "CLEAN_DONE": "洗护完成，服装已可出租",
    "MAINTENANCE": "服装已转入维修",
    "RETIRE": "服装已报废",
}


def _utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _request_snapshot(payload: ScanEventRequest) -> dict[str, Any]:
    return {
        "event_id": str(payload.event_id),
        "code": payload.code,
        "action": payload.action,
        "order_id": payload.order_id,
        "occurred_at": _utc(payload.occurred_at).isoformat(),
    }


def _lock_data_version(session: Session) -> tuple[SystemMeta, int]:
    meta = session.get(SystemMeta, "data_version", with_for_update=True)
    if meta is None:
        meta = SystemMeta(key="data_version", value="0")
        session.add(meta)
        session.flush()
    try:
        return meta, int(meta.value)
    except ValueError as exc:
        raise BusinessError(500, "DATA_VERSION_INVALID", "数据版本状态无效") from exc


def _replay_response(scan: ScanEvent, request: dict[str, Any]) -> ScanEventResponse:
    if scan.request_json != request:
        raise BusinessError(
            409,
            "EVENT_ID_REUSED",
            "同一事件编号不能用于不同请求",
            {"event_id": scan.event_id},
        )
    stored = dict(scan.response_json)
    stored["duplicate"] = True
    return ScanEventResponse.model_validate(stored)


def _lock_garment(session: Session, public_id: str) -> tuple[Garment, GarmentType]:
    row = session.execute(
        select(Garment, GarmentType)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(Garment.public_id == public_id)
        .with_for_update(of=Garment)
    ).one_or_none()
    if row is None:
        raise BusinessError(
            404,
            "GARMENT_NOT_FOUND",
            "二维码对应的服装不存在",
            {"public_id": public_id},
        )
    return row


def _lock_order(session: Session, order_id: int) -> RentalOrder:
    order = session.scalar(
        select(RentalOrder).where(RentalOrder.order_id == order_id).with_for_update()
    )
    if order is None:
        raise BusinessError(
            404,
            "ORDER_NOT_FOUND",
            "订单不存在",
            {"order_id": order_id},
        )
    return order


def _effective_order_status(order: RentalOrder, at: datetime) -> str:
    if order.status == "COMPLETED":
        return "COMPLETED"
    return "OVERDUE" if _utc(order.due_at) < at else "ACTIVE"


def _validate_transition(garment: Garment, action: str) -> None:
    allowed = ALLOWED_ACTIONS[garment.status]
    if action not in allowed:
        raise BusinessError(
            409,
            "INVALID_STATE_TRANSITION",
            "服装当前状态不允许执行该操作",
            {
                "current_status": garment.status,
                "action": action,
                "allowed_actions": allowed,
            },
        )


def _rental_days(order: RentalOrder) -> int:
    seconds = (_utc(order.due_at) - _utc(order.rented_at)).total_seconds()
    return max(1, min(14, math.ceil(seconds / 86400)))


def _checkout(
    session: Session,
    garment: Garment,
    garment_type: GarmentType,
    order_id: int | None,
    processed_at: datetime,
) -> int:
    if order_id is None:
        raise BusinessError(400, "ORDER_REQUIRED", "出租操作必须指定订单")
    order = _lock_order(session, order_id)
    status = _effective_order_status(order, processed_at)
    if status != "ACTIVE":
        raise BusinessError(
            409,
            "ORDER_NOT_ACTIVE",
            "只有进行中且未逾期的订单可以追加出租服装",
            {"order_id": order_id, "status": status},
        )
    days = _rental_days(order)
    item_id = (session.scalar(select(func.max(OrderItem.order_item_id))) or 0) + 1
    session.add(
        OrderItem(
            order_item_id=item_id,
            order_id=order_id,
            garment_id=garment.garment_id,
            daily_rent_cents=garment_type.daily_rent_cents,
            rental_days=days,
            subtotal_cents=garment_type.daily_rent_cents * days,
        )
    )
    session.flush()
    order.total_cents = int(
        session.scalar(
            select(func.coalesce(func.sum(OrderItem.subtotal_cents), 0)).where(
                OrderItem.order_id == order_id
            )
        )
        or 0
    )
    order.status = "ACTIVE"
    return order_id


def _current_rental_order(session: Session, garment_id: int) -> RentalOrder | None:
    return session.scalar(
        select(RentalOrder)
        .join(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .where(
            OrderItem.garment_id == garment_id,
            RentalOrder.status.in_(["ACTIVE", "OVERDUE"]),
        )
        .order_by(RentalOrder.rented_at.desc(), RentalOrder.order_id.desc())
        .limit(1)
        .with_for_update()
    )


def _return_order(session: Session, garment: Garment, order_id: int | None) -> RentalOrder:
    current = _current_rental_order(session, garment.garment_id)
    if current is None:
        raise BusinessError(
            409,
            "ACTIVE_ORDER_NOT_FOUND",
            "无法确定该服装的当前有效订单",
            {"garment_id": garment.garment_id},
        )
    if order_id is not None and current.order_id != order_id:
        raise BusinessError(
            409,
            "ORDER_MISMATCH",
            "指定订单不是该服装的当前有效订单",
            {"order_id": order_id, "current_order_id": current.order_id},
        )
    return current


def _finish_return(
    session: Session,
    order: RentalOrder,
    occurred_at: datetime,
    processed_at: datetime,
) -> None:
    session.flush()
    remaining = session.scalar(
        select(func.count())
        .select_from(OrderItem)
        .join(Garment, OrderItem.garment_id == Garment.garment_id)
        .where(OrderItem.order_id == order.order_id, Garment.status == "RENTED")
    )
    if remaining:
        order.status = _effective_order_status(order, processed_at)
        order.returned_at = None
    else:
        order.status = "COMPLETED"
        order.returned_at = occurred_at


def _process_new_scan(
    session: Session,
    payload: ScanEventRequest,
    secret: str,
    revision: int,
) -> ScanEventResponse:
    public_id = verify_qr_payload(payload.code, secret)
    garment, garment_type = _lock_garment(session, public_id)
    _validate_transition(garment, payload.action)
    processed_at = utc_now()
    occurred_at = _utc(payload.occurred_at)
    order_id: int | None = None
    returning_order: RentalOrder | None = None
    if payload.action == "CHECK_OUT":
        order_id = _checkout(session, garment, garment_type, payload.order_id, processed_at)
    elif payload.action == "RETURN":
        returning_order = _return_order(session, garment, payload.order_id)
        order_id = returning_order.order_id

    garment.status = TARGET_STATUS[payload.action]
    if returning_order is not None:
        _finish_return(session, returning_order, occurred_at, processed_at)

    event_id = (session.scalar(select(func.max(InventoryEvent.event_id))) or 0) + 1
    detail: dict[str, Any] = {"scan_event_id": str(payload.event_id)}
    if order_id is not None:
        order = returning_order or _lock_order(session, order_id)
        detail["order_no"] = order.order_no
    session.add(
        InventoryEvent(
            event_id=event_id,
            garment_id=garment.garment_id,
            order_id=order_id,
            event_type=payload.action,
            occurred_at=occurred_at,
            detail_json=detail,
        )
    )
    return ScanEventResponse(
        event_id=str(payload.event_id),
        duplicate=False,
        garment_id=garment.garment_id,
        garment_code=garment.garment_code,
        action=payload.action,
        status=garment.status,
        order_id=order_id,
        revision=revision,
        processed_at=processed_at,
        message=SUCCESS_MESSAGES[payload.action],
    )


def submit_scan_event(
    session: Session,
    payload: ScanEventRequest,
    secret: str,
    events: EventBus = event_bus,
) -> ScanEventResponse:
    request = _request_snapshot(payload)
    revision_to_publish: int | None = None
    try:
        with session.begin():
            meta, current_revision = _lock_data_version(session)
            existing = session.scalar(
                select(ScanEvent)
                .where(ScanEvent.event_id == str(payload.event_id))
                .with_for_update()
            )
            if existing is not None:
                response = _replay_response(existing, request)
            else:
                revision = current_revision + 1
                response = _process_new_scan(session, payload, secret, revision)
                stored_response = response.model_dump(mode="json")
                session.add(
                    ScanEvent(
                        event_id=str(payload.event_id),
                        code=payload.code,
                        action=payload.action,
                        garment_id=response.garment_id,
                        order_id=response.order_id,
                        occurred_at=_utc(payload.occurred_at),
                        processed_at=response.processed_at,
                        request_json=request,
                        response_json=stored_response,
                    )
                )
                meta.value = str(revision)
                session.flush()
                revision_to_publish = revision
    except IntegrityError:
        with session.begin():
            existing = session.scalar(
                select(ScanEvent)
                .where(ScanEvent.event_id == str(payload.event_id))
                .with_for_update()
            )
            if existing is None:
                raise
            response = _replay_response(existing, request)
    if revision_to_publish is not None:
        events.publish_data_changed(revision_to_publish)
    return response
