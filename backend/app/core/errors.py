import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

HTTP_ERRORS = {
    400: ("BAD_REQUEST", "请求参数有误，请检查输入内容"),
    404: ("NOT_FOUND", "请求的资源不存在"),
    409: ("CONFLICT", "当前数据状态冲突，请刷新后重试"),
    422: ("VALIDATION_ERROR", "请求参数校验失败"),
    500: ("INTERNAL_SERVER_ERROR", "服务端处理异常，请稍后重试"),
}


class BusinessError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "code": code,
            "message": message,
            "details": jsonable_encoder(details or {}),
        },
    )


async def handle_business_error(request: Request, exc: BusinessError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.details)


async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = HTTP_ERRORS.get(
        exc.status_code,
        (f"HTTP_{exc.status_code}", "请求处理失败，请稍后重试"),
    )
    details = exc.detail if isinstance(exc.detail, dict) else {}
    return error_response(exc.status_code, code, message, details)


async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    code, message = HTTP_ERRORS[422]
    return error_response(422, code, message, {"errors": exc.errors()})


async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.exception("数据库操作失败", exc_info=exc)
    return error_response(500, "DATABASE_ERROR", "数据库操作失败，请稍后重试")


async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("未处理的服务端异常", exc_info=exc)
    return error_response(500, *HTTP_ERRORS[500])


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(BusinessError, handle_business_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(SQLAlchemyError, handle_database_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
