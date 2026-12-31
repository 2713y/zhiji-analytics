from uuid import uuid4

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.errors import BusinessError
from backend.app.core.qr import build_qr_payload, qr_png_data_url
from backend.app.models import Garment, GarmentType, InventoryEvent, utc_now
from backend.app.schemas.garments import (
    GarmentCreateRequest,
    GarmentLabel,
    GarmentLabelResponse,
    GarmentResponse,
    GarmentTypeResponse,
    InventoryEventResponse,
    PageResponse,
)
from backend.app.services.mutations import MutationService


def garment_response(garment: Garment, type_name: str) -> GarmentResponse:
    return GarmentResponse(
        garment_id=garment.garment_id,
        garment_code=garment.garment_code,
        public_id=garment.public_id,
        type_id=garment.type_id,
        type_name=type_name,
        size=garment.size,
        color=garment.color,
        status=garment.status,
        purchase_date=garment.purchase_date,
        created_at=garment.created_at,
    )


def list_garments(
    session: Session,
    *,
    keyword: str | None,
    type_id: int | None,
    size: str | None,
    status: str | None,
    page: int,
    page_size: int,
) -> PageResponse[GarmentResponse]:
    conditions: list[ColumnElement[bool]] = []
    if keyword:
        conditions.append(
            or_(
                Garment.garment_code.contains(keyword, autoescape=True),
                Garment.public_id.contains(keyword, autoescape=True),
                GarmentType.type_name.contains(keyword, autoescape=True),
            )
        )
    if type_id is not None:
        conditions.append(Garment.type_id == type_id)
    if size is not None:
        conditions.append(Garment.size == size)
    if status is not None:
        conditions.append(Garment.status == status)

    total = session.scalar(
        select(func.count())
        .select_from(Garment)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(*conditions)
    )
    statement = (
        select(Garment, GarmentType.type_name)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .where(*conditions)
        .order_by(Garment.garment_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [
        garment_response(garment, type_name)
        for garment, type_name in session.execute(statement).all()
    ]
    return PageResponse(items=items, total=total or 0, page=page, page_size=page_size)


def list_garment_types(session: Session) -> list[GarmentTypeResponse]:
    types = session.scalars(select(GarmentType).order_by(GarmentType.type_id)).all()
    return [
        GarmentTypeResponse(
            type_id=item.type_id,
            type_code=item.type_code,
            type_name=item.type_name,
            style=item.style,
            daily_rent_cents=item.daily_rent_cents,
            deposit_cents=item.deposit_cents,
        )
        for item in types
    ]


def _insert_garment(session: Session, payload: GarmentCreateRequest) -> GarmentResponse:
    # 前置校验：品类不存在时在写入之前抛出，既不消耗自增主键也不占用任何行锁。
    garment_type = session.get(GarmentType, payload.type_id)
    if garment_type is None:
        raise BusinessError(
            404,
            "GARMENT_TYPE_NOT_FOUND",
            "服装品类不存在",
            {"type_id": payload.type_id},
        )
    # 以临时 UUID 唯一码插入，交由数据库分配自增主键，避免 select(max(id)) + 1 的并发碰撞。
    token = uuid4().hex
    garment = Garment(
        garment_code=f"TMP-{token}",
        public_id=f"tmp-{token}",
        type_id=payload.type_id,
        size=payload.size,
        color=payload.color,
        status="PENDING",
        purchase_date=payload.purchase_date,
        created_at=utc_now(),
    )
    session.add(garment)
    session.flush()
    garment.garment_code = f"{garment_type.type_code}-{garment.garment_id:06d}"
    garment.public_id = f"g{garment.garment_id:08d}"
    session.flush()
    return garment_response(garment, garment_type.type_name)


def create_garment(session: Session, payload: GarmentCreateRequest) -> GarmentResponse:
    try:
        result = MutationService(session).run(lambda db: _insert_garment(db, payload))
    except IntegrityError as exc:
        raise BusinessError(409, "GARMENT_CONFLICT", "服装编号冲突，请重试") from exc
    return result.value


def get_garment_history(session: Session, garment_id: int) -> list[InventoryEventResponse]:
    if session.get(Garment, garment_id) is None:
        raise BusinessError(
            404,
            "GARMENT_NOT_FOUND",
            "服装不存在",
            {"garment_id": garment_id},
        )
    events = session.scalars(
        select(InventoryEvent)
        .where(InventoryEvent.garment_id == garment_id)
        .order_by(InventoryEvent.occurred_at, InventoryEvent.event_id)
    ).all()
    return [
        InventoryEventResponse(
            event_id=event.event_id,
            garment_id=event.garment_id,
            order_id=event.order_id,
            event_type=event.event_type,
            occurred_at=event.occurred_at,
            detail_json=event.detail_json,
        )
        for event in events
    ]


def get_garment_labels(
    session: Session,
    garment_ids: list[int],
    secret: str,
) -> GarmentLabelResponse:
    unique_ids = list(dict.fromkeys(garment_ids))
    garments = session.scalars(select(Garment).where(Garment.garment_id.in_(unique_ids))).all()
    by_id = {garment.garment_id: garment for garment in garments}
    missing_ids = [garment_id for garment_id in unique_ids if garment_id not in by_id]
    if missing_ids:
        raise BusinessError(
            404,
            "GARMENT_NOT_FOUND",
            "部分服装不存在",
            {"garment_ids": missing_ids},
        )
    items = []
    for garment_id in garment_ids:
        garment = by_id[garment_id]
        payload = build_qr_payload(garment.public_id, secret)
        items.append(
            GarmentLabel(
                garment_id=garment.garment_id,
                garment_code=garment.garment_code,
                qr_payload=payload,
                qr_data_url=qr_png_data_url(payload),
            )
        )
    return GarmentLabelResponse(items=items)
