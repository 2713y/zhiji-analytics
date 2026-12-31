import csv
import hashlib
import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import delete, func, insert, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.app.models import (
    Base,
    Customer,
    Garment,
    GarmentType,
    ImportBatch,
    InventoryEvent,
    OrderItem,
    RentalOrder,
    ScanEvent,
    SystemMeta,
    utc_now,
)

TABLE_NAMES = (
    "garment_types",
    "garments",
    "customers",
    "rental_orders",
    "order_items",
    "inventory_events",
)
HEADERS = {
    "garment_types": [
        "type_id",
        "type_code",
        "type_name",
        "style",
        "daily_rent_cents",
        "deposit_cents",
    ],
    "garments": [
        "garment_id",
        "garment_code",
        "public_id",
        "type_id",
        "size",
        "color",
        "status",
        "purchase_date",
        "created_at",
    ],
    "customers": ["customer_id", "customer_name", "phone", "notes"],
    "rental_orders": [
        "order_id",
        "order_no",
        "customer_id",
        "status",
        "rented_at",
        "due_at",
        "returned_at",
        "total_cents",
        "created_at",
    ],
    "order_items": [
        "order_item_id",
        "order_id",
        "garment_id",
        "daily_rent_cents",
        "rental_days",
        "subtotal_cents",
    ],
    "inventory_events": [
        "event_id",
        "garment_id",
        "order_id",
        "event_type",
        "occurred_at",
        "detail_json",
    ],
}
MODELS = {
    "garment_types": GarmentType,
    "garments": Garment,
    "customers": Customer,
    "rental_orders": RentalOrder,
    "order_items": OrderItem,
    "inventory_events": InventoryEvent,
}
Row = dict[str, Any]
RawRow = dict[str, str]
RowParser = Callable[[RawRow], Row]


class ImportValidationError(ValueError):
    pass


class ImportConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class FileManifest:
    file_name: str
    file_sha256: str
    row_count: int


@dataclass(frozen=True)
class ValidatedImport:
    rows: dict[str, list[Row]]
    manifests: dict[str, FileManifest]
    expected_counts: dict[str, int]


@dataclass(frozen=True)
class ImportResult:
    status: str
    batch_group_id: str
    counts: dict[str, int]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_csv(data_dir: Path, table_name: str) -> tuple[list[RawRow], FileManifest]:
    file_name = f"{table_name}.csv"
    path = data_dir / file_name
    if not path.is_file():
        raise ImportValidationError(f"缺少必需文件：{file_name}")
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != HEADERS[table_name]:
                raise ImportValidationError(
                    f"{file_name} 表头不符：期望 {HEADERS[table_name]}，实际 {reader.fieldnames}"
                )
            rows = [dict(row) for row in reader]
    except UnicodeDecodeError as exc:
        raise ImportValidationError(f"{file_name} 不是有效 UTF-8 CSV") from exc
    manifest = FileManifest(file_name, _sha256(path), len(rows))
    return rows, manifest


def _required(row: RawRow, field: str) -> str:
    value = row.get(field, "")
    if value == "":
        raise ImportValidationError(f"字段 {field} 存在空必填值：{row}")
    return value


def _integer(row: RawRow, field: str, *, positive: bool = False) -> int:
    try:
        value = int(_required(row, field))
    except ValueError as exc:
        raise ImportValidationError(f"字段 {field} 不是整数：{row.get(field)!r}") from exc
    if positive and value <= 0:
        raise ImportValidationError(f"字段 {field} 必须大于 0：{value}")
    return value


def _timestamp(row: RawRow, field: str, *, optional: bool = False) -> datetime | None:
    raw = row.get(field, "")
    if optional and raw == "":
        return None
    if raw == "":
        raise ImportValidationError(f"字段 {field} 存在空必填值")
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ImportValidationError(f"字段 {field} 不是 ISO 8601 时间：{raw!r}") from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise ImportValidationError(f"字段 {field} 必须包含时区：{raw!r}")
    return value


def _parse_garment_type(row: RawRow) -> Row:
    deposit = _integer(row, "deposit_cents")
    if deposit < 0:
        raise ImportValidationError("deposit_cents 不得小于 0")
    return {
        "type_id": _integer(row, "type_id", positive=True),
        "type_code": _required(row, "type_code"),
        "type_name": _required(row, "type_name"),
        "style": _required(row, "style"),
        "daily_rent_cents": _integer(row, "daily_rent_cents", positive=True),
        "deposit_cents": deposit,
    }


def _parse_garment(row: RawRow) -> Row:
    try:
        purchase_date = date.fromisoformat(_required(row, "purchase_date"))
    except ValueError as exc:
        raise ImportValidationError(f"purchase_date 不是 YYYY-MM-DD 日期：{row['purchase_date']!r}") from exc
    size = _required(row, "size")
    status = _required(row, "status")
    if size not in {"XS", "S", "M", "L", "XL", "XXL", "FREE"}:
        raise ImportValidationError(f"未知服装尺码：{size}")
    if status not in {"PENDING", "AVAILABLE", "RENTED", "CLEANING", "MAINTENANCE", "RETIRED"}:
        raise ImportValidationError(f"未知服装状态：{status}")
    return {
        "garment_id": _integer(row, "garment_id", positive=True),
        "garment_code": _required(row, "garment_code"),
        "public_id": _required(row, "public_id"),
        "type_id": _integer(row, "type_id", positive=True),
        "size": size,
        "color": _required(row, "color"),
        "status": status,
        "purchase_date": purchase_date,
        "created_at": _timestamp(row, "created_at"),
    }


def _parse_customer(row: RawRow) -> Row:
    return {
        "customer_id": _integer(row, "customer_id", positive=True),
        "customer_name": _required(row, "customer_name"),
        "phone": _required(row, "phone"),
        "notes": row.get("notes", ""),
    }


def _parse_rental_order(row: RawRow) -> Row:
    status = _required(row, "status")
    if status not in {"COMPLETED", "ACTIVE", "OVERDUE"}:
        raise ImportValidationError(f"未知订单状态：{status}")
    rented_at = cast(datetime, _timestamp(row, "rented_at"))
    due_at = cast(datetime, _timestamp(row, "due_at"))
    returned_at = _timestamp(row, "returned_at", optional=True)
    created_at = cast(datetime, _timestamp(row, "created_at"))
    if created_at > rented_at or due_at < rented_at:
        raise ImportValidationError(f"订单时间顺序错误：{row['order_id']}")
    if returned_at is not None and returned_at < rented_at:
        raise ImportValidationError(f"订单归还时间早于租出时间：{row['order_id']}")
    if (status == "COMPLETED") != (returned_at is not None):
        raise ImportValidationError(f"订单状态与归还时间不一致：{row['order_id']}")
    return {
        "order_id": _integer(row, "order_id", positive=True),
        "order_no": _required(row, "order_no"),
        "customer_id": _integer(row, "customer_id", positive=True),
        "status": status,
        "rented_at": rented_at,
        "due_at": due_at,
        "returned_at": returned_at,
        "total_cents": _integer(row, "total_cents", positive=True),
        "created_at": created_at,
    }


def _parse_order_item(row: RawRow) -> Row:
    daily_rent = _integer(row, "daily_rent_cents", positive=True)
    rental_days = _integer(row, "rental_days", positive=True)
    subtotal = _integer(row, "subtotal_cents", positive=True)
    if not 1 <= rental_days <= 14:
        raise ImportValidationError(f"rental_days 超出 1～14：{rental_days}")
    if subtotal != daily_rent * rental_days:
        raise ImportValidationError(
            f"明细 {row['order_item_id']} 金额错误：{subtotal} != {daily_rent} * {rental_days}"
        )
    return {
        "order_item_id": _integer(row, "order_item_id", positive=True),
        "order_id": _integer(row, "order_id", positive=True),
        "garment_id": _integer(row, "garment_id", positive=True),
        "daily_rent_cents": daily_rent,
        "rental_days": rental_days,
        "subtotal_cents": subtotal,
    }


def _parse_inventory_event(row: RawRow) -> Row:
    raw_order_id = row.get("order_id", "")
    order_id = _integer(row, "order_id", positive=True) if raw_order_id else None
    event_type = _required(row, "event_type")
    allowed = {
        "STOCK_IN",
        "CHECK_OUT",
        "RETURN",
        "CLEAN",
        "CLEAN_DONE",
        "MAINTENANCE",
        "MAINTENANCE_DONE",
        "RETIRE",
    }
    if event_type not in allowed:
        raise ImportValidationError(f"未知库存事件类型：{event_type}")
    if event_type in {"CHECK_OUT", "RETURN"} and order_id is None:
        raise ImportValidationError(f"{event_type} 事件必须关联订单")
    try:
        detail = json.loads(_required(row, "detail_json"))
    except json.JSONDecodeError as exc:
        raise ImportValidationError(f"事件 {row['event_id']} 的 detail_json 不是有效 JSON") from exc
    if not isinstance(detail, dict):
        raise ImportValidationError(f"事件 {row['event_id']} 的 detail_json 必须是 JSON 对象")
    return {
        "event_id": _integer(row, "event_id", positive=True),
        "garment_id": _integer(row, "garment_id", positive=True),
        "order_id": order_id,
        "event_type": event_type,
        "occurred_at": _timestamp(row, "occurred_at"),
        "detail_json": detail,
    }


PARSERS: dict[str, RowParser] = {
    "garment_types": _parse_garment_type,
    "garments": _parse_garment,
    "customers": _parse_customer,
    "rental_orders": _parse_rental_order,
    "order_items": _parse_order_item,
    "inventory_events": _parse_inventory_event,
}


def _id_set(rows: Iterable[Row], field: str) -> set[int]:
    return {cast(int, row[field]) for row in rows}


def _ensure_unique(rows: list[Row], table_name: str, fields: tuple[str, ...]) -> None:
    for field in fields:
        values = [row[field] for row in rows]
        if len(values) != len(set(values)):
            raise ImportValidationError(f"{table_name}.{field} 存在重复值")


def _load_expected_counts(data_dir: Path) -> tuple[dict[str, int], dict[str, str]]:
    path = data_dir / "generation_summary.json"
    if not path.is_file():
        raise ImportValidationError("缺少 generation_summary.json")
    try:
        summary = json.loads(path.read_text(encoding="utf-8-sig"))
        counts = {name: int(summary["counts"][name]) for name in TABLE_NAMES}
        hashes = {str(key): str(value) for key, value in summary.get("file_sha256", {}).items()}
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ImportValidationError("generation_summary.json 结构或计数无效") from exc
    if any(count < 0 for count in counts.values()):
        raise ImportValidationError("generation_summary.json 包含负行数")
    return counts, hashes


def _validate_relationships(rows: dict[str, list[Row]]) -> None:
    for table_name, primary_key, uniques in (
        ("garment_types", "type_id", ("type_code",)),
        ("garments", "garment_id", ("garment_code", "public_id")),
        ("customers", "customer_id", ()),
        ("rental_orders", "order_id", ("order_no",)),
        ("order_items", "order_item_id", ()),
        ("inventory_events", "event_id", ()),
    ):
        _ensure_unique(rows[table_name], table_name, (primary_key, *uniques))

    type_ids = _id_set(rows["garment_types"], "type_id")
    garment_ids = _id_set(rows["garments"], "garment_id")
    customer_ids = _id_set(rows["customers"], "customer_id")
    order_ids = _id_set(rows["rental_orders"], "order_id")
    if any(cast(int, row["type_id"]) not in type_ids for row in rows["garments"]):
        raise ImportValidationError("garments.type_id 存在无效外键")
    if any(cast(int, row["customer_id"]) not in customer_ids for row in rows["rental_orders"]):
        raise ImportValidationError("rental_orders.customer_id 存在无效外键")

    subtotals = {order_id: 0 for order_id in order_ids}
    order_garments: set[tuple[int, int]] = set()
    for item in rows["order_items"]:
        order_id = cast(int, item["order_id"])
        garment_id = cast(int, item["garment_id"])
        if order_id not in order_ids or garment_id not in garment_ids:
            raise ImportValidationError(f"订单明细存在无效外键：{item['order_item_id']}")
        key = (order_id, garment_id)
        if key in order_garments:
            raise ImportValidationError(f"订单 {order_id} 重复包含服装 {garment_id}")
        order_garments.add(key)
        subtotals[order_id] += cast(int, item["subtotal_cents"])
    for order in rows["rental_orders"]:
        order_id = cast(int, order["order_id"])
        if cast(int, order["total_cents"]) != subtotals[order_id]:
            raise ImportValidationError(
                f"订单 {order_id} 总额错误：{order['total_cents']} != {subtotals[order_id]}"
            )

    for event in rows["inventory_events"]:
        if cast(int, event["garment_id"]) not in garment_ids:
            raise ImportValidationError(f"库存事件存在无效服装外键：{event['event_id']}")
        if event["order_id"] is not None and cast(int, event["order_id"]) not in order_ids:
            raise ImportValidationError(f"库存事件存在无效订单外键：{event['event_id']}")


def validate_csv_data(data_dir: Path) -> ValidatedImport:
    expected_counts, expected_hashes = _load_expected_counts(data_dir)
    rows: dict[str, list[Row]] = {}
    manifests: dict[str, FileManifest] = {}
    for table_name in TABLE_NAMES:
        raw_rows, manifest = _read_csv(data_dir, table_name)
        manifests[table_name] = manifest
        if manifest.row_count != expected_counts[table_name]:
            raise ImportValidationError(
                f"{manifest.file_name} 行数 {manifest.row_count} 与摘要 {expected_counts[table_name]} 不符"
            )
        expected_hash = expected_hashes.get(manifest.file_name)
        if expected_hash is not None and manifest.file_sha256 != expected_hash:
            raise ImportValidationError(f"{manifest.file_name} SHA256 与 generation_summary.json 不符")
        try:
            rows[table_name] = [PARSERS[table_name](row) for row in raw_rows]
        except ImportValidationError as exc:
            raise ImportValidationError(f"{manifest.file_name}：{exc}") from exc
    _validate_relationships(rows)
    return ValidatedImport(rows, manifests, expected_counts)


def _database_counts(session: Session) -> dict[str, int]:
    return {
        table_name: int(session.scalar(select(func.count()).select_from(model)) or 0)
        for table_name, model in MODELS.items()
    }


def _verify_database_counts(session: Session, expected: dict[str, int]) -> dict[str, int]:
    actual = _database_counts(session)
    if actual != expected:
        raise ImportValidationError(f"导入后数据库行数 {actual} 与摘要 {expected} 不符")
    return actual


def _completed_hashes(session: Session) -> dict[str, str]:
    statement = select(ImportBatch.file_name, ImportBatch.file_sha256).where(
        ImportBatch.status == "COMPLETED"
    )
    return {file_name: file_hash for file_name, file_hash in session.execute(statement)}


def _has_business_data(session: Session) -> bool:
    return any(_database_counts(session).values()) or bool(_completed_hashes(session))


def _delete_existing_data(session: Session) -> None:
    for model in (
        ScanEvent,
        InventoryEvent,
        OrderItem,
        RentalOrder,
        Garment,
        Customer,
        GarmentType,
        ImportBatch,
    ):
        session.execute(delete(model))


def _insert_rows(session: Session, table_name: str, rows: list[Row], batch_size: int) -> None:
    model = MODELS[table_name]
    for start in range(0, len(rows), batch_size):
        session.execute(insert(model), rows[start : start + batch_size])


def _set_data_version(session: Session) -> None:
    meta = session.get(SystemMeta, "data_version")
    if meta is None:
        session.add(SystemMeta(key="data_version", value="1"))
    else:
        meta.value = "1"


def _safe_manifests(data_dir: Path) -> dict[str, FileManifest]:
    manifests: dict[str, FileManifest] = {}
    for table_name in TABLE_NAMES:
        file_name = f"{table_name}.csv"
        path = data_dir / file_name
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as source:
                row_count = max(sum(1 for _ in csv.reader(source)) - 1, 0)
            manifests[table_name] = FileManifest(file_name, _sha256(path), row_count)
        except (OSError, UnicodeDecodeError, csv.Error):
            manifests[table_name] = FileManifest(file_name, "", 0)
    return manifests


def _record_failure(engine: Engine, data_dir: Path, batch_group_id: str, error: Exception) -> None:
    now = utc_now()
    manifests = _safe_manifests(data_dir)
    with Session(engine) as session, session.begin():
        for table_name in TABLE_NAMES:
            manifest = manifests[table_name]
            session.add(
                ImportBatch(
                    batch_group_id=batch_group_id,
                    file_name=manifest.file_name,
                    file_sha256=manifest.file_sha256,
                    row_count=manifest.row_count,
                    success_count=0,
                    failure_count=manifest.row_count,
                    status="FAILED",
                    error_message=str(error),
                    started_at=now,
                    finished_at=now,
                )
            )


def import_csv_data(
    engine: Engine,
    data_dir: Path,
    *,
    replace: bool = False,
    batch_size: int = 2000,
) -> ImportResult:
    if batch_size <= 0:
        raise ValueError("batch_size 必须大于 0")
    Base.metadata.create_all(engine)
    batch_group_id = str(uuid.uuid4())
    try:
        validated = validate_csv_data(data_dir)
    except Exception as exc:
        _record_failure(engine, data_dir, batch_group_id, exc)
        raise

    try:
        with Session(engine) as session, session.begin():
            if not replace and _completed_hashes(session) == {
                manifest.file_name: manifest.file_sha256 for manifest in validated.manifests.values()
            }:
                counts = _verify_database_counts(session, validated.expected_counts)
                meta = session.get(SystemMeta, "data_version")
                if meta is None or meta.value != "1":
                    raise ImportValidationError("重复导入校验失败：system_meta.data_version 不是 1")
                return ImportResult("ALREADY_IMPORTED", batch_group_id, counts)
            if _has_business_data(session) and not replace:
                raise ImportConflict("数据库已有导入数据；文件哈希变化时必须明确使用 --replace")
            if replace:
                _delete_existing_data(session)

            started_at = utc_now()
            batches: dict[str, ImportBatch] = {}
            for table_name in TABLE_NAMES:
                manifest = validated.manifests[table_name]
                batch = ImportBatch(
                    batch_group_id=batch_group_id,
                    file_name=manifest.file_name,
                    file_sha256=manifest.file_sha256,
                    row_count=manifest.row_count,
                    success_count=0,
                    failure_count=0,
                    status="RUNNING",
                    started_at=started_at,
                )
                batches[table_name] = batch
                session.add(batch)
            session.flush()

            for table_name in TABLE_NAMES:
                _insert_rows(session, table_name, validated.rows[table_name], batch_size)
                batches[table_name].success_count = validated.expected_counts[table_name]

            counts = _verify_database_counts(session, validated.expected_counts)
            _set_data_version(session)
            finished_at = utc_now()
            for batch in batches.values():
                batch.status = "COMPLETED"
                batch.finished_at = finished_at
            return ImportResult("IMPORTED", batch_group_id, counts)
    except Exception as exc:
        _record_failure(engine, data_dir, batch_group_id, exc)
        raise


__all__ = [
    "ImportConflict",
    "ImportResult",
    "ImportValidationError",
    "import_csv_data",
    "validate_csv_data",
]
