"""确定性分析口径。

订单指标按 rented_at 所在日期归属，金额为订单明细小计之和。单件利用率采用
[租出时间, 实际归还时间或应还时间) 与查询区间的交集，不足一天按一天计；
可运营天数为采购日期与查询区间较晚者至结束日的自然日数（含首尾）。
地形日利用率为当日出租件次 / 当日已采购且非 PENDING、RETIRED 的品类服装数，
两种利用率均限制在 0～1。
"""

from collections import OrderedDict
from collections.abc import Callable, Hashable
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from threading import RLock
from typing import Any, TypeVar, cast
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ValidationError
from sqlalchemy import ColumnElement, Integer, and_, case, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.app.core.cache import analytics_cache
from backend.app.core.errors import BusinessError
from backend.app.models import Garment, GarmentType, OrderItem, RentalOrder, SystemMeta
from backend.app.schemas.analytics import (
    CategoryRankItemResponse,
    CategoryRankResponse,
    DashboardSummaryResponse,
    Granularity,
    Metric,
    TerrainMetric,
    TerrainResponse,
    TrendPointResponse,
    TrendResponse,
    UtilizationItemResponse,
    UtilizationResponse,
)
from backend.app.schemas.garments import GarmentStatus

HISTORICAL_END = date(2026, 6, 30)
GARMENT_STATUSES: tuple[GarmentStatus, ...] = (
    "PENDING",
    "AVAILABLE",
    "RENTED",
    "CLEANING",
    "MAINTENANCE",
    "RETIRED",
)
OPERATIONAL_STATUSES = ("AVAILABLE", "RENTED", "CLEANING", "MAINTENANCE")
CACHE_SIZE = 128

ResponseT = TypeVar("ResponseT", bound=BaseModel)
CacheKey = tuple[Hashable, ...]
_CACHE: WeakKeyDictionary[Engine, OrderedDict[CacheKey, BaseModel]] = WeakKeyDictionary()
_CACHE_LOCK = RLock()


def _generated_at() -> datetime:
    return datetime.now(timezone.utc)


def _data_version(session: Session) -> int:
    meta = session.get(SystemMeta, "data_version")
    if meta is None:
        return 0
    try:
        return int(meta.value)
    except ValueError as exc:
        raise BusinessError(500, "DATA_VERSION_INVALID", "数据版本状态无效") from exc


def _cached(
    session: Session,
    key: CacheKey,
    model: type[ResponseT],
    builder: Callable[[], ResponseT],
) -> ResponseT:
    """两级缓存：进程内 LRU（L1）→ 版本化 Redis（L2）→ 数据库构建。

    L1 命中直接返回**同一对象引用**，以满足
    ``test_cache_is_reused_only_within_the_same_data_version`` 的 ``is`` 断言。
    L2 的键包含 ``data_version``，写操作推进版本号后旧键自然失效。
    """

    engine = cast(Engine, session.get_bind())
    with _CACHE_LOCK:
        cache = _CACHE.get(engine)
        if cache is not None and key in cache:
            value = cast(ResponseT, cache.pop(key))
            cache[key] = value
            return value

    version = key[1] if isinstance(key[1], int) else 0
    fingerprint = sha256(repr(key).encode("utf-8")).hexdigest()[:40]
    redis_cache = analytics_cache()
    payload = redis_cache.get(version, fingerprint)
    if payload is not None:
        try:
            restored = model.model_validate(payload)
        except ValidationError:
            restored = None
        if restored is not None:
            _remember(engine, key, restored)
            return restored

    value = builder()
    _remember(engine, key, value)
    redis_cache.set(version, fingerprint, value.model_dump(mode="json"))
    return value


def _remember(engine: Engine, key: CacheKey, value: BaseModel) -> None:
    with _CACHE_LOCK:
        cache = _CACHE.setdefault(engine, OrderedDict())
        cache[key] = value
        while len(cache) > CACHE_SIZE:
            cache.popitem(last=False)


def _as_date(value: date | str) -> date:
    return date.fromisoformat(value) if isinstance(value, str) else value


def _max_business_date(session: Session) -> date:
    value = session.scalar(select(func.max(RentalOrder.rented_at)))
    if value is None:
        return HISTORICAL_END
    if isinstance(value, datetime):
        return value.date()
    return _as_date(value)


def _date_range(
    session: Session,
    start: date | None,
    end: date | None,
) -> tuple[date, date]:
    resolved_end = end or _max_business_date(session)
    resolved_start = start or resolved_end - timedelta(days=29)
    if resolved_start > resolved_end:
        raise BusinessError(
            422,
            "INVALID_DATE_RANGE",
            "开始日期不能晚于结束日期",
            {"start": resolved_start.isoformat(), "end": resolved_end.isoformat()},
        )
    return resolved_start, resolved_end


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(start, time.min),
        datetime.combine(end + timedelta(days=1), time.min),
    )


def _date_conditions(start: date, end: date) -> tuple[ColumnElement[bool], ...]:
    start_at, end_at = _bounds(start, end)
    return RentalOrder.rented_at >= start_at, RentalOrder.rented_at < end_at


def _order_totals(
    session: Session,
    start: date,
    end: date,
    type_id: int | None,
) -> tuple[int, int, int]:
    statement = (
        select(
            func.count(func.distinct(RentalOrder.order_id)),
            func.count(OrderItem.order_item_id),
            func.coalesce(func.sum(OrderItem.subtotal_cents), 0),
        )
        .select_from(RentalOrder)
        .outerjoin(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .where(*_date_conditions(start, end))
    )
    if type_id is not None:
        statement = statement.join(Garment, OrderItem.garment_id == Garment.garment_id).where(
            Garment.type_id == type_id
        )
    row = session.execute(statement).one()
    return int(row[0]), int(row[1]), int(row[2])


def _daily_order_aggregates(
    session: Session,
    start: date,
    end: date,
    type_id: int | None = None,
) -> list[tuple[date, int, int, int]]:
    day = func.date(RentalOrder.rented_at)
    statement = (
        select(
            day,
            func.count(func.distinct(RentalOrder.order_id)),
            func.count(OrderItem.order_item_id),
            func.coalesce(func.sum(OrderItem.subtotal_cents), 0),
        )
        .select_from(RentalOrder)
        .outerjoin(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .where(*_date_conditions(start, end))
        .group_by(day)
        .order_by(day)
    )
    if type_id is not None:
        statement = statement.join(Garment, OrderItem.garment_id == Garment.garment_id).where(
            Garment.type_id == type_id
        )
    return [
        (_as_date(row[0]), int(row[1]), int(row[2]), int(row[3]))
        for row in session.execute(statement)
    ]


def _build_summary(
    session: Session,
    start: date,
    end: date,
    type_id: int | None,
    revision: int,
) -> DashboardSummaryResponse:
    order_count, rental_count, revenue_cents = _order_totals(session, start, end, type_id)
    status_statement = select(Garment.status, func.count()).group_by(Garment.status)
    if type_id is not None:
        status_statement = status_statement.where(Garment.type_id == type_id)
    status_distribution = dict.fromkeys(GARMENT_STATUSES, 0)
    status_distribution.update(
        {cast(GarmentStatus, status): int(count) for status, count in session.execute(status_statement)}
    )
    overdue_statement = (
        select(func.count())
        .select_from(RentalOrder)
        .where(RentalOrder.status == "OVERDUE")
    )
    if type_id is not None:
        overdue_statement = overdue_statement.where(
            select(OrderItem.order_id)
            .join(Garment, OrderItem.garment_id == Garment.garment_id)
            .where(
                OrderItem.order_id == RentalOrder.order_id,
                Garment.type_id == type_id,
            )
            .exists()
        )
    overdue_orders = int(session.scalar(overdue_statement) or 0)
    return DashboardSummaryResponse(
        start=start,
        end=end,
        order_count=order_count,
        rental_count=rental_count,
        revenue_cents=revenue_cents,
        average_order_cents=revenue_cents // order_count if order_count else 0,
        available_garments=status_distribution["AVAILABLE"],
        active_rentals=status_distribution["RENTED"],
        overdue_orders=overdue_orders,
        status_distribution=status_distribution,
        revision=revision,
        generated_at=_generated_at(),
    )


def get_dashboard_summary(
    session: Session,
    *,
    start: date | None,
    end: date | None,
    type_id: int | None,
) -> DashboardSummaryResponse:
    revision = _data_version(session)
    resolved_start, resolved_end = _date_range(session, start, end)
    return _cached(
        session,
        ("summary", revision, resolved_start, resolved_end, type_id),
        DashboardSummaryResponse,
        lambda: _build_summary(session, resolved_start, resolved_end, type_id, revision),
    )


def _period_start(value: date, granularity: Granularity) -> date:
    if granularity == "week":
        return value - timedelta(days=value.weekday())
    if granularity == "month":
        return value.replace(day=1)
    return value


def _next_period(value: date, granularity: Granularity) -> date:
    if granularity == "week":
        return value + timedelta(days=7)
    if granularity == "month":
        return date(value.year + value.month // 12, value.month % 12 + 1, 1)
    return value + timedelta(days=1)


def _build_trend(
    session: Session,
    start: date,
    end: date,
    granularity: Granularity,
    metric: Metric,
    type_id: int | None,
    revision: int,
) -> TrendResponse:
    aggregates: dict[date, list[int]] = {}
    for day, order_count, rental_count, revenue_cents in _daily_order_aggregates(
        session, start, end, type_id
    ):
        period = _period_start(day, granularity)
        values = aggregates.setdefault(period, [0, 0, 0])
        values[0] += order_count
        values[1] += rental_count
        values[2] += revenue_cents
    points: list[TrendPointResponse] = []
    period = _period_start(start, granularity)
    final_period = _period_start(end, granularity)
    while period <= final_period:
        order_count, rental_count, revenue_cents = aggregates.get(period, [0, 0, 0])
        points.append(
            TrendPointResponse(
                period=period.isoformat(),
                order_count=order_count,
                rental_count=rental_count,
                revenue_cents=revenue_cents,
            )
        )
        period = _next_period(period, granularity)
    return TrendResponse(
        start=start,
        end=end,
        granularity=granularity,
        metric=metric,
        points=points,
        revision=revision,
        generated_at=_generated_at(),
    )


def get_trend(
    session: Session,
    *,
    start: date | None,
    end: date | None,
    granularity: Granularity,
    metric: Metric,
    type_id: int | None,
) -> TrendResponse:
    revision = _data_version(session)
    resolved_start, resolved_end = _date_range(session, start, end)
    return _cached(
        session,
        ("trend", revision, resolved_start, resolved_end, granularity, metric, type_id),
        TrendResponse,
        lambda: _build_trend(
            session,
            resolved_start,
            resolved_end,
            granularity,
            metric,
            type_id,
            revision,
        ),
    )


def _build_category_rank(
    session: Session,
    start: date,
    end: date,
    metric: Metric,
    limit: int,
    revision: int,
) -> CategoryRankResponse:
    in_range = and_(OrderItem.order_id == RentalOrder.order_id, *_date_conditions(start, end))
    order_count = func.count(func.distinct(RentalOrder.order_id)).label("order_count")
    rental_count = func.count(RentalOrder.order_id).label("rental_count")
    revenue_cents = func.coalesce(
        func.sum(
            case(
                (RentalOrder.order_id.is_not(None), OrderItem.subtotal_cents),
                else_=0,
            )
        ),
        0,
    ).label("revenue_cents")
    metric_columns = {
        "order_count": order_count,
        "rental_count": rental_count,
        "revenue_cents": revenue_cents,
    }
    rows = session.execute(
        select(GarmentType.type_id, GarmentType.type_name, order_count, rental_count, revenue_cents)
        .select_from(GarmentType)
        .outerjoin(Garment, Garment.type_id == GarmentType.type_id)
        .outerjoin(OrderItem, OrderItem.garment_id == Garment.garment_id)
        .outerjoin(RentalOrder, in_range)
        .group_by(GarmentType.type_id, GarmentType.type_name)
        .order_by(metric_columns[metric].desc(), GarmentType.type_id)
        .limit(limit)
    ).all()
    return CategoryRankResponse(
        start=start,
        end=end,
        metric=metric,
        items=[
            CategoryRankItemResponse(
                type_id=row.type_id,
                type_name=row.type_name,
                order_count=int(row.order_count),
                rental_count=int(row.rental_count),
                revenue_cents=int(row.revenue_cents),
            )
            for row in rows
        ],
        revision=revision,
        generated_at=_generated_at(),
    )


def get_category_rank(
    session: Session,
    *,
    start: date | None,
    end: date | None,
    metric: Metric,
    limit: int,
) -> CategoryRankResponse:
    revision = _data_version(session)
    resolved_start, resolved_end = _date_range(session, start, end)
    return _cached(
        session,
        ("category-rank", revision, resolved_start, resolved_end, metric, limit),
        CategoryRankResponse,
        lambda: _build_category_rank(
            session, resolved_start, resolved_end, metric, limit, revision
        ),
    )


def _terrain_daily_aggregates(
    session: Session,
    start: date,
    end: date,
) -> list[tuple[int, date, int, int]]:
    day = func.date(RentalOrder.rented_at)
    rows = session.execute(
        select(
            Garment.type_id,
            day,
            func.count(OrderItem.order_item_id),
            func.coalesce(func.sum(OrderItem.subtotal_cents), 0),
        )
        .select_from(RentalOrder)
        .join(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .join(Garment, OrderItem.garment_id == Garment.garment_id)
        .where(*_date_conditions(start, end))
        .group_by(Garment.type_id, day)
    ).all()
    return [(int(row[0]), _as_date(row[1]), int(row[2]), int(row[3])) for row in rows]


def _terrain_stock(
    session: Session,
    categories: list[int],
    days: list[date],
) -> dict[int, list[int]]:
    daily_counts = [
        func.coalesce(func.sum(case((Garment.purchase_date <= day, 1), else_=0)), 0).label(
            f"stock_{index}"
        )
        for index, day in enumerate(days)
    ]
    rows = session.execute(
        select(Garment.type_id, *daily_counts)
        .where(
            Garment.status.in_(OPERATIONAL_STATUSES),
            Garment.type_id.in_(categories),
            Garment.purchase_date <= days[-1],
        )
        .group_by(Garment.type_id)
    ).all()
    return {int(row[0]): [int(value) for value in row[1:]] for row in rows}


def _build_terrain(
    session: Session,
    day_count: int,
    metric: TerrainMetric,
    revision: int,
) -> TerrainResponse:
    end = _max_business_date(session)
    start = end - timedelta(days=day_count - 1)
    days = [start + timedelta(days=index) for index in range(day_count)]
    category_rows = session.execute(
        select(GarmentType.type_id, GarmentType.type_name).order_by(GarmentType.type_id)
    ).all()
    category_ids = [int(row.type_id) for row in category_rows]
    category_indexes = {type_id: index for index, type_id in enumerate(category_ids)}
    day_indexes = {day: index for index, day in enumerate(days)}
    rentals = [[0 for _ in days] for _ in category_ids]
    revenues = [[0 for _ in days] for _ in category_ids]
    utilization = [[0.0 for _ in days] for _ in category_ids]
    for type_id, day, rental_count, revenue_cents in _terrain_daily_aggregates(session, start, end):
        category_index = category_indexes[type_id]
        day_index = day_indexes[day]
        rentals[category_index][day_index] = rental_count
        revenues[category_index][day_index] = revenue_cents
    stocks = _terrain_stock(session, category_ids, days)
    for category_index, type_id in enumerate(category_ids):
        category_stock = stocks.get(type_id, [0] * day_count)
        for day_index, rental_count in enumerate(rentals[category_index]):
            stock = category_stock[day_index]
            utilization[category_index][day_index] = (
                round(min(1.0, rental_count / stock), 6) if stock else 0.0
            )
    return TerrainResponse(
        days=days,
        depths=[row.type_name for row in category_rows],
        metrics={
            "rental_count": rentals,
            "revenue_cents": revenues,
            "utilization": utilization,
        },
        revision=revision,
        generated_at=_generated_at(),
    )


def get_terrain(
    session: Session,
    *,
    days: int,
    metric: TerrainMetric,
) -> TerrainResponse:
    revision = _data_version(session)
    return _cached(
        session,
        ("terrain", revision, days, metric),
        TerrainResponse,
        lambda: _build_terrain(session, days, metric, revision),
    )


def _available_days_expression(start: date, end: date) -> ColumnElement[int]:
    total_days = (end - start).days + 1
    return case(
        (Garment.purchase_date > end, 0),
        (
            Garment.purchase_date > start,
            func.cast(func.julianday(end) - func.julianday(Garment.purchase_date), Integer) + 1,
        ),
        else_=total_days,
    )


def _utilization_expressions(
    session: Session,
    start: date,
    end: date,
) -> tuple[ColumnElement[Any], ColumnElement[int], ColumnElement[Any]]:
    start_at, end_at = _bounds(start, end)
    actual_end = func.coalesce(RentalOrder.returned_at, RentalOrder.due_at)
    dialect = session.get_bind().dialect.name
    if dialect == "mysql":
        overlap_start = func.greatest(RentalOrder.rented_at, start_at)
        overlap_end = func.least(actual_end, end_at)
        seconds: ColumnElement[Any] = func.timestampdiff(
            text("SECOND"), overlap_start, overlap_end
        )
        available_days = case(
            (Garment.purchase_date > end, 0),
            (
                Garment.purchase_date > start,
                func.datediff(end, Garment.purchase_date) + 1,
            ),
            else_=(end - start).days + 1,
        )
    else:
        overlap_start = func.max(RentalOrder.rented_at, start_at)
        overlap_end = func.min(actual_end, end_at)
        seconds = (func.julianday(overlap_end) - func.julianday(overlap_start)) * 86400
        available_days = _available_days_expression(start, end)
    overlap_days = case(
        (
            and_(RentalOrder.order_id.is_not(None), overlap_end > overlap_start),
            func.ceil(seconds / 86400),
        ),
        else_=0,
    )
    rented_days = func.coalesce(func.sum(overlap_days), 0).label("rented_days")
    available_days = available_days.label("available_days")
    ratio = case(
        (available_days > 0, rented_days * 1.0 / available_days),
        else_=0.0,
    )
    utilization = case((ratio > 1, 1.0), else_=ratio).label("utilization")
    return rented_days, available_days, utilization


def _build_utilization(
    session: Session,
    start: date,
    end: date,
    type_id: int | None,
    page: int,
    page_size: int,
) -> UtilizationResponse:
    conditions = [Garment.type_id == type_id] if type_id is not None else []
    total = int(
        session.scalar(select(func.count()).select_from(Garment).where(*conditions)) or 0
    )
    rented_days, available_days, utilization = _utilization_expressions(session, start, end)
    rows = session.execute(
        select(
            Garment.garment_id,
            Garment.garment_code,
            GarmentType.type_name,
            rented_days,
            available_days,
        )
        .select_from(Garment)
        .join(GarmentType, Garment.type_id == GarmentType.type_id)
        .outerjoin(OrderItem, OrderItem.garment_id == Garment.garment_id)
        .outerjoin(RentalOrder, RentalOrder.order_id == OrderItem.order_id)
        .where(*conditions)
        .group_by(
            Garment.garment_id,
            Garment.garment_code,
            GarmentType.type_name,
            Garment.purchase_date,
        )
        .order_by(utilization, Garment.garment_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return UtilizationResponse(
        items=[
            UtilizationItemResponse(
                garment_id=int(row.garment_id),
                garment_code=row.garment_code,
                type_name=row.type_name,
                rented_days=int(row.rented_days),
                available_days=int(row.available_days),
                utilization=round(
                    min(1.0, max(0.0, float(row.rented_days) / int(row.available_days))),
                    6,
                )
                if row.available_days
                else 0.0,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_utilization(
    session: Session,
    *,
    start: date | None,
    end: date | None,
    type_id: int | None,
    page: int,
    page_size: int,
) -> UtilizationResponse:
    revision = _data_version(session)
    resolved_start, resolved_end = _date_range(session, start, end)
    return _cached(
        session,
        (
            "utilization",
            revision,
            resolved_start,
            resolved_end,
            type_id,
            page,
            page_size,
        ),
        UtilizationResponse,
        lambda: _build_utilization(
            session, resolved_start, resolved_end, type_id, page, page_size
        ),
    )
