from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.schemas.analytics import DashboardSummaryResponse
from backend.app.services.analytics import get_dashboard_summary

router = APIRouter(prefix="/api/v1", tags=["dashboard"])
Database = Annotated[Session, Depends(get_db)]


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
def dashboard_summary(
    db: Database,
    start: date | None = None,
    end: date | None = None,
    type_id: Annotated[int | None, Query(gt=0)] = None,
) -> DashboardSummaryResponse:
    return get_dashboard_summary(db, start=start, end=end, type_id=type_id)
