"""Print current seed-data row counts, for the one-click local launcher."""

from __future__ import annotations

from sqlalchemy import create_engine, text

from backend.app.core.config import get_settings

TABLES = ("garments", "inventory_events", "rental_orders")


def main() -> None:
    engine = create_engine(get_settings().database_url)
    counts: list[int] = []
    with engine.connect() as conn:
        for table in TABLES:
            try:
                counts.append(conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar_one())  # noqa: S608
            except Exception:  # noqa: BLE001 - table missing before the first migration
                counts.append(0)
    print(" ".join(str(value) for value in counts))


if __name__ == "__main__":
    main()
