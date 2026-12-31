from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.auth import require_role
from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.core.ratelimit import write_rate_limit
from backend.app.schemas.scan import (
    DemoScanSampleResponse,
    ScanEventRequest,
    ScanEventResponse,
)
from backend.app.services.scan import get_demo_scan_samples, submit_scan_event

router = APIRouter(prefix="/api/v1", tags=["scan"])
Database = Annotated[Session, Depends(get_db)]


@router.post(
    "/scan-events",
    response_model=ScanEventResponse,
    dependencies=[Depends(write_rate_limit), Depends(require_role("staff"))],
)
def scan_event_create(db: Database, payload: ScanEventRequest) -> ScanEventResponse:
    secret = get_settings().qr_secret.get_secret_value()
    return submit_scan_event(db, payload, secret)


@router.get("/scan-events/demo-samples", response_model=DemoScanSampleResponse)
def scan_event_demo_samples(db: Database) -> DemoScanSampleResponse:
    """返回当前基准数据下可直接提交的扫码样本，供前端一键填充。"""

    secret = get_settings().qr_secret.get_secret_value()
    return get_demo_scan_samples(db, secret)
