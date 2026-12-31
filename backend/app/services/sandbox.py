"""公网沙盒自愈：按需重置基准数据 + 定时任务。

重置复用**冻结的** ``import_csv_data(..., replace=True)`` 导入契约，因此
163,938 行基准数据的三层核验与 SHA-256 幂等语义与命令行导入完全一致。

关键细节：导入会把 ``system_meta.data_version`` 复位成 ``1``。若直接沿用，
分析层 ``rev1`` 的缓存键会在重置后命中上一次导入的陈旧结果。因此这里在导入
成功后把版本号推进为 ``重置前版本号 + 1``，保证版本号在多次重置之间单调递增，
"写后失效"语义不会被重置破坏。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.app.importers.csv_import import import_csv_data
from backend.app.models import OrderItem, RentalOrder, SystemMeta

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SandboxResetResult:
    status: str
    batch_group_id: str
    row_counts: dict[str, int]
    previous_version: int
    revision: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "batch_group_id": self.batch_group_id,
            "row_counts": dict(self.row_counts),
            "previous_version": self.previous_version,
            "revision": self.revision,
        }


def _read_version(session: Session) -> int:
    meta = session.get(SystemMeta, "data_version")
    if meta is None:
        return 0
    try:
        return int(meta.value)
    except ValueError:
        return 0


def reset_sandbox_database(engine: Engine, data_dir: Path) -> SandboxResetResult:
    if not data_dir.is_dir():
        raise FileNotFoundError(f"基准数据目录不存在：{data_dir}")

    with Session(engine) as session:
        previous = _read_version(session)

    result = import_csv_data(engine, data_dir, replace=True)

    with Session(engine) as session, session.begin():
        meta = session.get(SystemMeta, "data_version", with_for_update=True)
        revision = max(previous, _read_version(session)) + 1
        if meta is None:
            session.add(SystemMeta(key="data_version", value=str(revision)))
        else:
            meta.value = str(revision)

    return SandboxResetResult(
        status=result.status,
        batch_group_id=result.batch_group_id,
        row_counts=dict(result.counts),
        previous_version=previous,
        revision=revision,
    )


def sandbox_snapshot(engine: Engine) -> dict[str, Any]:
    """只读探针：给健康检查与前端沙盒状态卡使用。"""

    with Session(engine) as session:
        revision = _read_version(session)
        orders = session.scalar(select(RentalOrder.order_id).limit(1))
        items = session.scalar(select(OrderItem.order_item_id).limit(1))
    return {
        "revision": revision,
        "has_business_data": orders is not None or items is not None,
    }


_scheduler: Any = None


def start_sandbox_scheduler(
    engine: Engine,
    data_dir: Path,
    *,
    interval_hours: float,
) -> Any:
    """``interval_hours > 0`` 时启动周期自愈；返回调度器便于关闭。"""

    global _scheduler
    if interval_hours <= 0:
        return None
    if _scheduler is not None:
        return _scheduler
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
    except ImportError:  # pragma: no cover - 依赖缺失时静默禁用自愈
        LOGGER.warning("未安装 apscheduler，跳过沙盒定时自愈")
        return None

    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

    def _job() -> None:
        try:
            outcome = reset_sandbox_database(engine, data_dir)
            LOGGER.info("沙盒自愈完成：revision=%s rows=%s", outcome.revision, outcome.row_counts)
        except Exception:  # noqa: BLE001 - 定时任务不得因单次失败而中断
            LOGGER.exception("沙盒自愈失败")

    scheduler.add_job(
        _job,
        trigger="interval",
        hours=interval_hours,
        id="zhiji-sandbox-reset",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    return scheduler


def stop_sandbox_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    try:
        _scheduler.shutdown(wait=False)
    except Exception:  # noqa: BLE001 - 关闭异常不影响进程退出
        LOGGER.debug("关闭沙盒调度器时出错", exc_info=True)
    finally:
        _scheduler = None


__all__ = [
    "SandboxResetResult",
    "reset_sandbox_database",
    "sandbox_snapshot",
    "start_sandbox_scheduler",
    "stop_sandbox_scheduler",
]
