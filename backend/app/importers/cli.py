import argparse
import sys
from pathlib import Path
from typing import Sequence

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.config import get_settings
from backend.app.importers.csv_import import ImportConflict, ImportValidationError, import_csv_data


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="校验并导入织机 zhiji-v1 六表 CSV 数据")
    parser.add_argument("--data-dir", type=Path, required=True, help="generated_data 目录")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="在单事务内按子表到父表删除现有数据并重导；失败恢复导入前状态",
    )
    parser.add_argument("--batch-size", type=int, default=2000, help="bulk insert 每批行数，默认 2000")
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.batch_size <= 0:
        _parser().error("--batch-size 必须大于 0")
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        result = import_csv_data(
            engine,
            args.data_dir,
            replace=args.replace,
            batch_size=args.batch_size,
        )
    except (ImportValidationError, ImportConflict, SQLAlchemyError, OSError) as exc:
        print(f"导入失败：{exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"状态：{result.status}")
    print(f"批次：{result.batch_group_id}")
    for table_name, count in result.counts.items():
        print(f"{table_name}: {count}")
    print("system_meta.data_version: 1")
    return 0


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
