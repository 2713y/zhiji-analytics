from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.schemas.analytics import AnalysisRunStatusResponse
from backend.app.services.analysis_runs import get_analysis_run

router = APIRouter(prefix="/api/v1/analysis-runs", tags=["analysis-runs"])
Database = Annotated[Session, Depends(get_db)]


@router.get("/{run_id}", response_model=AnalysisRunStatusResponse)
def analysis_run_status(run_id: int, db: Database) -> AnalysisRunStatusResponse:
    return get_analysis_run(db, run_id)
