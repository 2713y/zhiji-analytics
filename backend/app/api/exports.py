from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.services.exports import build_orders_workbook

router = APIRouter(prefix="/api/v1/exports", tags=["exports"])
Database = Annotated[Session, Depends(get_db)]
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/orders.xlsx")
def export_orders(
    db: Database,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> StreamingResponse:
    output = build_orders_workbook(db, start, end)
    filename = f"orders_{start.isoformat()}_{end.isoformat()}.xlsx"
    return StreamingResponse(
        output,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
