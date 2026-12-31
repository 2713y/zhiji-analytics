import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.core.events import EventBus, event_bus
from backend.app.core.qr import build_qr_payload, verify_qr_payload
from backend.app.models import (
    Garment,
    GarmentType,
    InventoryEvent,
    OrderItem,
    RentalOrder,
    ScanEvent,
    utc_now,
)
from backend.app.schemas.scan import (
    DemoScanSample,
    DemoScanSampleResponse,
    ScanEventRequest,
    ScanEventResponse,
)
from backend.app.services.mutations import bump_data_version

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
DEMO_SAMPLE_LABELS = {
    "RETURN": "归还（在租服装）",
    "CLEAN_DONE": "洗护完成（洗护中服装）",
    "CLEAN": "送洗（洗护中服装）",
    "STOCK_IN": "入库（待入库服装）",
    "CHECK_OUT": "出租（在库服装）",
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
    session.add(
        OrderItem(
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


@dataclass(frozen=True)
class _ScanOutcome:
    garment_id: int
    garment_code: str
    status: str
    order_id: int | None
    action: str
    processed_at: datetime
    message: str


def _process_new_scan(
    session: Session,
    payload: ScanEventRequest,
    secret: str,
) -> _ScanOutcome:
    # 顺序严格为：验签 -> 锁定单件服装 -> 状态机校验 -> 业务写入；
    # 任何前置校验失败都发生在 INSERT / flush 之前，零锁占用且不消耗自增主键。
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

    detail: dict[str, Any] = {"scan_event_id": str(payload.event_id)}
    if order_id is not None:
        order = returning_order or _lock_order(session, order_id)
        detail["order_no"] = order.order_no
    session.add(
        InventoryEvent(
            garment_id=garment.garment_id,
            order_id=order_id,
            event_type=payload.action,
            occurred_at=occurred_at,
            detail_json=detail,
        )
    )
    session.flush()
    return _ScanOutcome(
        garment_id=garment.garment_id,
        garment_code=garment.garment_code,
        status=garment.status,
        order_id=order_id,
        action=payload.action,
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
            # 幂等重放优先：命中既有事件直接返回，整个过程不触碰任何全局锁。
            existing = session.scalar(
                select(ScanEvent)
                .where(ScanEvent.event_id == str(payload.event_id))
                .with_for_update()
            )
            if existing is not None:
                response = _replay_response(existing, request)
            else:
                outcome = _process_new_scan(session, payload, secret)
                # 数据版本号推进放在业务写入全部 flush 之后的事务最末尾。
                revision = bump_data_version(session)
                response = ScanEventResponse(
                    event_id=str(payload.event_id),
                    duplicate=False,
                    garment_id=outcome.garment_id,
                    garment_code=outcome.garment_code,
                    action=outcome.action,
                    status=outcome.status,
                    order_id=outcome.order_id,
                    revision=revision,
                    processed_at=outcome.processed_at,
                    message=outcome.message,
                )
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
                        response_json=response.model_dump(mode="json"),
                    )
                )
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


def _demo_sample(
    action: str,
    garment: Garment,
    secret: str,
    *,
    order_id: int | None = None,
    requires_new_order: bool = False,
    note: str = "",
) -> DemoScanSample:
    return DemoScanSample(
        action=action,
        label=DEMO_SAMPLE_LABELS[action],
        code=build_qr_payload(garment.public_id, secret),
        garment_id=garment.garment_id,
        garment_code=garment.garment_code,
        public_id=garment.public_id,
        order_id=order_id,
        requires_new_order=requires_new_order,
        note=note,
    )


def _garment_with_status(session: Session, status: str) -> Garment | None:
    return session.scalar(
        select(Garment)
        .where(Garment.status == status)
        .order_by(Garment.garment_id)
        .limit(1)
    )


def get_demo_scan_samples(
    session: Session,
    secret: str,
    *,
    now: datetime | None = None,
) -> DemoScanSampleResponse:
    """构造可直接提交的演示扫码样本（纯只读，不加锁、不写库）。"""

    processed_at = _utc(now or utc_now())
    items: list[DemoScanSample] = []

    rented = session.execute(
        select(Garment, RentalOrder.order_id)
        .join(OrderItem, OrderItem.garment_id == Garment.garment_id)
        .join(RentalOrder, RentalOrder.order_id == OrderItem.order_id)
        .where(Garment.status == "RENTED", RentalOrder.status.in_(["ACTIVE", "OVERDUE"]))
        .order_by(RentalOrder.rented_at.desc(), Garment.garment_id)
        .limit(1)
    ).first()
    if rented is not None:
        items.append(
            _demo_sample(
                "RETURN",
                rented[0],
                secret,
                order_id=int(rented[1]),
                note="这些服装当前在租，扫码即可完成归还并进入洗护。",
            )
        )

    cleaning = _garment_with_status(session, "CLEANING")
    if cleaning is not None:
        items.append(
            _demo_sample(
                "CLEAN_DONE",
                cleaning,
                secret,
                note="洗护完成后服装回到可出租状态。",
            )
        )
        items.append(
            _demo_sample("CLEAN", cleaning, secret, note="洗护中的服装可重复记录送洗事件。")
        )

    pending = _garment_with_status(session, "PENDING")
    if pending is not None:
        items.append(
            _demo_sample("STOCK_IN", pending, secret, note="待入库服装扫码后即可出租。")
        )

    active_order = session.scalar(
        select(RentalOrder)
        .where(RentalOrder.status == "ACTIVE", RentalOrder.due_at > processed_at)
        .order_by(RentalOrder.order_id)
        .limit(1)
    )
    checkout_garments = session.scalars(
        select(Garment)
        .where(Garment.status == "AVAILABLE")
        .order_by(Garment.garment_id)
        .limit(2)
    ).all()
    if checkout_garments:
        if active_order is not None:
            items.append(
                _demo_sample(
                    "CHECK_OUT",
                    checkout_garments[0],
                    secret,
                    order_id=active_order.order_id,
                    note="把在库服装追加到当前未逾期的活跃订单。",
                )
            )
        elif len(checkout_garments) == 2:
            first, second = checkout_garments
            items.append(
                _demo_sample(
                    "CHECK_OUT",
                    first,
                    secret,
                    requires_new_order=True,
                    note="基准数据没有未逾期活跃订单：先用本件服装创建今日订单。",
                )
            )
            items.append(
                _demo_sample(
                    "CHECK_OUT",
                    second,
                    secret,
                    requires_new_order=True,
                    note="订单创建成功后，把上一步返回的订单 ID 填入本件服装再出租。",
                )
            )
        else:
            items.append(
                _demo_sample(
                    "CHECK_OUT",
                    checkout_garments[0],
                    secret,
                    requires_new_order=True,
                    note="没有可追加的活跃订单：先以本件服装创建今日订单。",
                )
            )

    return DemoScanSampleResponse(
        items=items,
        today=date(
            processed_at.year,
            processed_at.month,
            processed_at.day,
        ),
        fresh_order_due_at=processed_at + timedelta(days=3),
    )
