from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.auth import require_admin_token
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.services.sandbox import reset_sandbox_database, sandbox_snapshot

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin_token)],
)


@router.get("/sandbox-status")
def read_sandbox_status(session: Session = Depends(get_db)) -> dict[str, Any]:
    settings = get_settings()
    return {
        **sandbox_snapshot(session.get_bind()),
        "seed_data_dir": str(settings.seed_data_dir),
        "auto_reset_hours": settings.sandbox_auto_reset_hours,
    }


@router.post("/sandbox-reset")
def trigger_sandbox_reset(session: Session = Depends(get_db)) -> dict[str, Any]:
    """按冻结的导入契约重建 163,938 行基准演示数据。"""

    settings = get_settings()
    outcome = reset_sandbox_database(session.get_bind(), settings.seed_data_dir)
    return outcome.as_dict()
