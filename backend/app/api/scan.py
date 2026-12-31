from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.database import get_db
from backend.app.schemas.scan import ScanEventRequest, ScanEventResponse
from backend.app.services.scan import submit_scan_event

router = APIRouter(prefix="/api/v1", tags=["scan"])
Database = Annotated[Session, Depends(get_db)]


@router.post("/scan-events", response_model=ScanEventResponse)
def scan_event_create(db: Database, payload: ScanEventRequest) -> ScanEventResponse:
    secret = get_settings().qr_secret.get_secret_value()
    return submit_scan_event(db, payload, secret)
