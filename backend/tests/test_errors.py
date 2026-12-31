import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.errors import BusinessError, register_exception_handlers


@pytest.mark.parametrize("status_code", [400, 404, 409, 422, 500])
def test_business_errors_use_unified_contract(status_code: int) -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/error")
    def error() -> None:
        raise BusinessError(status_code, "TEST_ERROR", "中文错误信息", {"field": "value"})

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/error")

    assert response.status_code == status_code
    assert response.json() == {
        "code": "TEST_ERROR",
        "message": "中文错误信息",
        "details": {"field": "value"},
    }
    assert "detail" not in response.json()


def test_unexpected_error_uses_unified_500_contract() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/error")
    def error() -> None:
        raise RuntimeError("private failure")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/error")

    assert response.status_code == 500
    assert response.json() == {
        "code": "INTERNAL_SERVER_ERROR",
        "message": "服务端处理异常，请稍后重试",
        "details": {},
    }


def test_framework_404_uses_unified_contract() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    with TestClient(app) as client:
        response = client.get("/missing")

    assert response.status_code == 404
    assert response.json() == {
        "code": "NOT_FOUND",
        "message": "请求的资源不存在",
        "details": {},
    }
