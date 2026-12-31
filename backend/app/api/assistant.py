from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.llm import llm_budget
from backend.app.core.ratelimit import llm_rate_limit
from backend.app.schemas.assistant import AssistantQueryRequest, AssistantResponse
from backend.app.services.assistant import query_assistant

router = APIRouter(prefix="/api/v1", tags=["assistant"])
Database = Annotated[Session, Depends(get_db)]


@router.post(
    "/assistant/query",
    response_model=AssistantResponse,
    dependencies=[Depends(llm_rate_limit)],
)
def assistant_query(db: Database, payload: AssistantQueryRequest) -> AssistantResponse:
    # 云端 LLM 每日额度熔断：超额后静默降级为确定性规则引擎，接口永不报错。
    use_llm = llm_budget.try_acquire()
    return query_assistant(db, payload.question, use_llm=use_llm)
