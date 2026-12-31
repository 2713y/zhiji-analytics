from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.schemas.assistant import AssistantQueryRequest, AssistantResponse
from backend.app.services.assistant import query_assistant

router = APIRouter(prefix="/api/v1", tags=["assistant"])
Database = Annotated[Session, Depends(get_db)]


@router.post("/assistant/query", response_model=AssistantResponse)
def assistant_query(db: Database, payload: AssistantQueryRequest) -> AssistantResponse:
    return query_assistant(db, payload.question)
