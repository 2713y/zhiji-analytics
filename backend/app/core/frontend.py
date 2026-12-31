from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.core.errors import BusinessError


def mount_frontend(app: FastAPI, frontend_dist: Path) -> None:
    dist = frontend_dist.resolve()
    index_path = dist / "index.html"
    assets_path = dist / "assets"
    if not index_path.is_file() or not assets_path.is_dir():
        raise RuntimeError(f"前端构建目录无效：{dist}")

    app.mount("/assets", StaticFiles(directory=assets_path), name="frontend-assets")

    @app.get("/{full_path:path}", response_class=FileResponse, include_in_schema=False)
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise BusinessError(404, "NOT_FOUND", "请求的资源不存在")
        return FileResponse(index_path)
