from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.database import get_db
from backend.app.main import app


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def use_database(database_url: str) -> Engine:
    test_engine = create_engine(database_url)
    test_session_factory = sessionmaker(bind=test_engine, class_=Session)

    def override_get_db() -> Generator[Session, None, None]:
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return test_engine


def test_health_database_success(client: TestClient) -> None:
    test_engine = use_database("sqlite+pysqlite:///:memory:")
    try:
        response = client.get("/api/v1/health")
    finally:
        test_engine.dispose()

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "service": "zhiji",
        "api_version": "v1",
    }


def test_health_database_failure(client: TestClient, tmp_path: Path) -> None:
    database_path = tmp_path / "missing" / "health.db"
    test_engine = use_database(f"sqlite+pysqlite:///{database_path.as_posix()}")
    try:
        response = client.get("/api/v1/health")
    finally:
        test_engine.dispose()

    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "DATABASE_UNAVAILABLE"
    assert body["message"] == "数据库连接失败"
    assert body["details"]["exception"] == "OperationalError"
    assert "unable to open database file" in body["details"]["reason"]


def test_api_docs_are_disabled_by_default(client: TestClient) -> None:
    """公网默认不暴露接口文档；需要时用 ZHIJI_ENABLE_DOCS=true 打开。"""
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path


def test_create_app_can_enable_docs() -> None:
    """打开开关后 /openapi.json 恢复可用（不依赖进程级 settings）。"""
    from backend.app.main import create_app

    app = create_app(enable_docs=True)
    with TestClient(app) as docs_client:
        response = docs_client.get("/openapi.json")

    assert response.status_code == 200
    assert "/api/v1/health" in response.json()["paths"]

