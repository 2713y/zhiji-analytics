from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class GarmentType(Base):
    __tablename__ = "garment_types"
    __table_args__ = (
        CheckConstraint("daily_rent_cents > 0", name="ck_garment_types_daily_rent_positive"),
        CheckConstraint("deposit_cents >= 0", name="ck_garment_types_deposit_nonnegative"),
    )

    type_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    type_code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    type_name: Mapped[str] = mapped_column(String(100), nullable=False)
    style: Mapped[str] = mapped_column(String(255), nullable=False)
    daily_rent_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    deposit_cents: Mapped[int] = mapped_column(Integer, nullable=False)


class Garment(Base):
    __tablename__ = "garments"
    __table_args__ = (
        CheckConstraint(
            "size IN ('XS','S','M','L','XL','XXL','FREE')",
            name="ck_garments_size",
        ),
        CheckConstraint(
            "status IN ('PENDING','AVAILABLE','RENTED','CLEANING','MAINTENANCE','RETIRED')",
            name="ck_garments_status",
        ),
        Index("ix_garments_type_size_status", "type_id", "size", "status"),
    )

    garment_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    garment_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    public_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    type_id: Mapped[int] = mapped_column(
        ForeignKey("garment_types.type_id", ondelete="RESTRICT"), nullable=False
    )
    size: Mapped[str] = mapped_column(String(8), nullable=False)
    color: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    purchase_date: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    customer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(64), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


class RentalOrder(Base):
    __tablename__ = "rental_orders"
    __table_args__ = (
        CheckConstraint("total_cents > 0", name="ck_rental_orders_total_positive"),
        CheckConstraint("created_at <= rented_at", name="ck_rental_orders_created_before_rented"),
        CheckConstraint("due_at >= rented_at", name="ck_rental_orders_due_after_rented"),
        CheckConstraint(
            "returned_at IS NULL OR returned_at >= rented_at",
            name="ck_rental_orders_returned_after_rented",
        ),
        CheckConstraint(
            "status IN ('COMPLETED','ACTIVE','OVERDUE')",
            name="ck_rental_orders_status",
        ),
        CheckConstraint(
            "(status = 'COMPLETED' AND returned_at IS NOT NULL) OR "
            "(status IN ('ACTIVE','OVERDUE') AND returned_at IS NULL)",
            name="ck_rental_orders_status_returned_at",
        ),
        Index("ix_rental_orders_rented_status", "rented_at", "status"),
        Index("ix_rental_orders_customer_id", "customer_id"),
    )

    order_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    order_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.customer_id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    rented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("daily_rent_cents > 0", name="ck_order_items_daily_rent_positive"),
        CheckConstraint("rental_days BETWEEN 1 AND 14", name="ck_order_items_rental_days"),
        CheckConstraint("subtotal_cents > 0", name="ck_order_items_subtotal_positive"),
        CheckConstraint(
            "subtotal_cents = daily_rent_cents * rental_days",
            name="ck_order_items_amount_formula",
        ),
        CheckConstraint(
            "order_item_id > 0 AND order_id > 0 AND garment_id > 0",
            name="ck_order_items_positive_ids",
        ),
        Index("ix_order_items_order_garment", "order_id", "garment_id", unique=True),
        Index("ix_order_items_order_id", "order_id"),
        Index("ix_order_items_garment_id", "garment_id"),
    )

    order_item_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("rental_orders.order_id", ondelete="CASCADE"), nullable=False
    )
    garment_id: Mapped[int] = mapped_column(
        ForeignKey("garments.garment_id", ondelete="RESTRICT"), nullable=False
    )
    daily_rent_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    rental_days: Mapped[int] = mapped_column(Integer, nullable=False)
    subtotal_cents: Mapped[int] = mapped_column(Integer, nullable=False)


class InventoryEvent(Base):
    __tablename__ = "inventory_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('STOCK_IN','CHECK_OUT','RETURN','CLEAN','CLEAN_DONE',"
            "'MAINTENANCE','MAINTENANCE_DONE','RETIRE')",
            name="ck_inventory_events_type",
        ),
        CheckConstraint(
            "event_type NOT IN ('CHECK_OUT','RETURN') OR order_id IS NOT NULL",
            name="ck_inventory_events_order_required",
        ),
        Index("ix_inventory_events_garment_occurred", "garment_id", "occurred_at"),
        Index("ix_inventory_events_order_id", "order_id"),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    garment_id: Mapped[int] = mapped_column(
        ForeignKey("garments.garment_id", ondelete="RESTRICT"), nullable=False
    )
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("rental_orders.order_id", ondelete="RESTRICT")
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ImportBatch(Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RUNNING','COMPLETED','FAILED')",
            name="ck_import_batches_status",
        ),
        CheckConstraint(
            "row_count >= 0 AND success_count >= 0 AND failure_count >= 0",
            name="ck_import_batches_counts_nonnegative",
        ),
        Index("ix_import_batches_batch_group_id", "batch_group_id"),
        Index("ix_import_batches_file_status", "file_name", "status"),
    )

    batch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_group_id: Mapped[str] = mapped_column(String(36), nullable=False)
    file_name: Mapped[str] = mapped_column(String(64), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','RUNNING','COMPLETED','FAILED')",
            name="ck_analysis_runs_status",
        ),
        CheckConstraint("revision >= 0", name="ck_analysis_runs_revision_nonnegative"),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_analysis_runs_finished_after_started",
        ),
        Index("ix_analysis_runs_revision_status", "revision", "status"),
    )

    run_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    algorithm: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScanEvent(Base):
    __tablename__ = "scan_events"

    scan_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(512), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    garment_id: Mapped[int | None] = mapped_column(
        ForeignKey("garments.garment_id", ondelete="RESTRICT")
    )
    order_id: Mapped[int | None] = mapped_column(
        ForeignKey("rental_orders.order_id", ondelete="RESTRICT")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    request_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class SystemMeta(Base):
    __tablename__ = "system_meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
