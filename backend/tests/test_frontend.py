from io import BytesIO
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.errors import register_exception_handlers
from backend.app.core.frontend import mount_frontend


def test_frontend_routes_assets_and_api_not_found(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<main>织机</main>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/api/v1/example")
    def example() -> dict[str, bool]:
        return {"ok": True}

    mount_frontend(app, tmp_path)
    with TestClient(app) as client:
        for path in ("/", "/orders", "/garments", "/insights", "/assistant", "/scan"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.text == "<main>织机</main>"
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert asset.text == "console.log('ok')"
        assert client.get("/api/v1/example").json() == {"ok": True}
        for path in ("/api", "/api/v1/missing"):
            response = client.get(path)
            assert response.status_code == 404
            assert response.json()["code"] == "NOT_FOUND"


def test_export_response_contract(client: TestClient) -> None:
    response = client.get("/api/v1/exports/orders.xlsx?start=2026-01-01&end=2026-01-31")
    assert response.status_code == 200
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-disposition"] == (
        'attachment; filename="orders_2026-01-01_2026-01-31.xlsx"'
    )
    assert response.content.startswith(b"PK")
