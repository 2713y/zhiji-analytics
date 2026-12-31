import csv
import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.importers.csv_import import HEADERS, TABLE_NAMES, ImportValidationError, import_csv_data
from backend.app.models import Base, Garment, ImportBatch, InventoryEvent, OrderItem, RentalOrder, SystemMeta


def _rows(table_name: str) -> list[dict[str, object]]:
    datasets = {
        "garment_types": [
            {
                "type_id": 1,
                "type_code": "HF",
                "type_name": "汉服",
                "style": "古风",
                "daily_rent_cents": 12000,
                "deposit_cents": 30000,
            }
        ],
        "garments": [
            {
                "garment_id": 1,
                "garment_code": "HF-000001",
                "public_id": "g00000001",
                "type_id": 1,
                "size": "M",
                "color": "黛紫",
                "status": "AVAILABLE",
                "purchase_date": "2023-01-01",
                "created_at": "2023-01-01T09:00:00+08:00",
            }
        ],
        "customers": [
            {
                "customer_id": 1,
                "customer_name": "星澜剧社",
                "phone": "TEST-000001",
                "notes": "",
            }
        ],
        "rental_orders": [
            {
                "order_id": 1,
                "order_no": "ZJ20230102000001",
                "customer_id": 1,
                "status": "COMPLETED",
                "rented_at": "2023-01-02T09:00:00+08:00",
                "due_at": "2023-01-04T09:00:00+08:00",
                "returned_at": "2023-01-04T09:00:00+08:00",
                "total_cents": 24000,
                "created_at": "2023-01-02T08:30:00+08:00",
            }
        ],
        "order_items": [
            {
                "order_item_id": 1,
                "order_id": 1,
                "garment_id": 1,
                "daily_rent_cents": 12000,
                "rental_days": 2,
                "subtotal_cents": 24000,
            }
        ],
        "inventory_events": [
            {
                "event_id": 1,
                "garment_id": 1,
                "order_id": "",
                "event_type": "STOCK_IN",
                "occurred_at": "2023-01-01T09:00:00+08:00",
                "detail_json": {"source": "purchase"},
            },
            {
                "event_id": 2,
                "garment_id": 1,
                "order_id": 1,
                "event_type": "CHECK_OUT",
                "occurred_at": "2023-01-02T09:00:00+08:00",
                "detail_json": {"order_no": "ZJ20230102000001"},
            },
            {
                "event_id": 3,
                "garment_id": 1,
                "order_id": 1,
                "event_type": "RETURN",
                "occurred_at": "2023-01-04T09:00:00+08:00",
                "detail_json": {},
            },
            {
                "event_id": 4,
                "garment_id": 1,
                "order_id": 1,
                "event_type": "CLEAN_DONE",
                "occurred_at": "2023-01-05T09:00:00+08:00",
                "detail_json": {"result": "passed"},
            },
        ],
    }
    return datasets[table_name]


def _write_summary(data_dir: Path) -> None:
    counts = {}
    hashes = {}
    for table_name in TABLE_NAMES:
        path = data_dir / f"{table_name}.csv"
        counts[table_name] = len(_rows(table_name))
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    summary = {"schema_version": "zhiji-v1", "counts": counts, "file_sha256": hashes}
    (data_dir / "generation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False), encoding="utf-8"
    )


def _write_csv(data_dir: Path, table_name: str, rows: list[dict[str, object]]) -> None:
    path = data_dir / f"{table_name}.csv"
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=HEADERS[table_name])
        writer.writeheader()
        for row in rows:
            output = dict(row)
            if isinstance(output.get("detail_json"), dict):
                output["detail_json"] = json.dumps(output["detail_json"], ensure_ascii=False)
            writer.writerow(output)


def _write_dataset(data_dir: Path) -> None:
    for table_name in TABLE_NAMES:
        _write_csv(data_dir, table_name, _rows(table_name))
    _write_summary(data_dir)


def _engine(tmp_path: Path) -> Engine:
    return create_engine(f"sqlite+pysqlite:///{(tmp_path / 'import-test.db').as_posix()}")


def test_import_small_csv_and_json_object(tmp_path: Path) -> None:
    data_dir = tmp_path / "generated_data"
    data_dir.mkdir()
    _write_dataset(data_dir)
    engine = _engine(tmp_path)
    try:
        result = import_csv_data(engine, data_dir, batch_size=2)

        assert result.status == "IMPORTED"
        assert result.counts == {name: len(_rows(name)) for name in TABLE_NAMES}
        with Session(engine) as session:
            event = session.get(InventoryEvent, 1)
            assert event is not None
            assert event.detail_json == {"source": "purchase"}
            assert session.get(SystemMeta, "data_version").value == "1"
            batches = session.scalars(select(ImportBatch)).all()
            assert len(batches) == 6
            assert all(batch.status == "COMPLETED" for batch in batches)
            assert all(batch.success_count == batch.row_count for batch in batches)
            assert all(batch.finished_at is not None for batch in batches)
    finally:
        engine.dispose()


def test_amount_error_replace_rolls_back_to_original_data(tmp_path: Path) -> None:
    data_dir = tmp_path / "generated_data"
    data_dir.mkdir()
    _write_dataset(data_dir)
    engine = _engine(tmp_path)
    try:
        import_csv_data(engine, data_dir)
        invalid_items = _rows("order_items")
        invalid_items[0]["subtotal_cents"] = 24001
        _write_csv(data_dir, "order_items", invalid_items)
        _write_summary(data_dir)

        with pytest.raises(ImportValidationError, match="金额错误"):
            import_csv_data(engine, data_dir, replace=True)

        with Session(engine) as session:
            assert session.get(OrderItem, 1).subtotal_cents == 24000
            assert session.get(RentalOrder, 1).total_cents == 24000
            assert session.get(SystemMeta, "data_version").value == "1"
            assert session.scalar(select(func.count()).select_from(InventoryEvent)) == 4
            failed = session.scalars(
                select(ImportBatch)
                .where(ImportBatch.status == "FAILED")
                .order_by(ImportBatch.batch_id)
            ).all()
            assert len(failed) == 6
            assert all(batch.finished_at is not None for batch in failed)
            assert all("金额错误" in (batch.error_message or "") for batch in failed)
            assert session.scalar(
                select(func.count()).select_from(ImportBatch).where(ImportBatch.status == "COMPLETED")
            ) == 6
    finally:
        engine.dispose()


def test_mid_insert_failure_rolls_back_every_table(tmp_path: Path) -> None:
    data_dir = tmp_path / "generated_data"
    data_dir.mkdir()
    _write_dataset(data_dir)
    engine = _engine(tmp_path)
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(text("""
                CREATE TRIGGER reject_event BEFORE INSERT ON inventory_events
                WHEN NEW.event_id = 3
                BEGIN
                    SELECT RAISE(ABORT, 'forced event failure');
                END
            """))

        with pytest.raises(IntegrityError, match="forced event failure"):
            import_csv_data(engine, data_dir, batch_size=1)

        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(RentalOrder)) == 0
            assert session.scalar(select(func.count()).select_from(OrderItem)) == 0
            assert session.scalar(select(func.count()).select_from(InventoryEvent)) == 0
            assert session.scalar(select(func.count()).select_from(SystemMeta)) == 0
            assert session.scalar(
                select(func.count()).select_from(ImportBatch).where(ImportBatch.status == "COMPLETED")
            ) == 0
            assert session.scalar(
                select(func.count()).select_from(ImportBatch).where(ImportBatch.status == "FAILED")
            ) == 6
    finally:
        engine.dispose()


def test_same_file_hashes_are_idempotent(tmp_path: Path) -> None:
    data_dir = tmp_path / "generated_data"
    data_dir.mkdir()
    _write_dataset(data_dir)
    engine = _engine(tmp_path)
    try:
        first = import_csv_data(engine, data_dir)
        second = import_csv_data(engine, data_dir)

        assert first.status == "IMPORTED"
        assert second.status == "ALREADY_IMPORTED"
        assert second.counts == first.counts
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ImportBatch)) == 6
            assert session.scalar(select(func.count()).select_from(RentalOrder)) == 1
            assert session.scalar(select(func.count()).select_from(OrderItem)) == 1
    finally:
        engine.dispose()



def test_replace_reimports_same_hashes_after_demo_mutations(tmp_path: Path) -> None:
    data_dir = tmp_path / "generated_data"
    data_dir.mkdir()
    _write_dataset(data_dir)
    engine = _engine(tmp_path)
    try:
        first = import_csv_data(engine, data_dir)
        with Session(engine) as session, session.begin():
            garment = session.get(Garment, 1)
            meta = session.get(SystemMeta, "data_version")
            assert garment is not None and meta is not None
            garment.status = "PENDING"
            meta.value = "7"

        replaced = import_csv_data(engine, data_dir, replace=True)

        assert replaced.status == "IMPORTED"
        assert replaced.counts == first.counts
        with Session(engine) as session:
            assert session.get(Garment, 1).status == "AVAILABLE"
            assert session.get(SystemMeta, "data_version").value == "1"
            assert session.scalar(
                select(func.count()).select_from(ImportBatch).where(ImportBatch.status == "COMPLETED")
            ) == 6
    finally:
        engine.dispose()
