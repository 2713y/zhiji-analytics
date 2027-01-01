from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend.app.api.analysis_runs import router as analysis_runs_router
from backend.app.api.admin import router as admin_router
from backend.app.api.analytics import router as analytics_router
from backend.app.api.assistant import router as assistant_router
from backend.app.api.auth import router as auth_router
from backend.app.api.dashboard import router as dashboard_router
from backend.app.api.events import router as events_router
from backend.app.api.garments import router as garments_router
from backend.app.core.frontend import mount_frontend
from backend.app.api.exports import router as exports_router
from backend.app.api.health import router as health_router
from backend.app.api.orders import router as orders_router
from backend.app.api.scan import router as scan_router
from backend.app.core.config import get_settings
from backend.app.core.database import SessionLocal, engine
from backend.app.core.errors import register_exception_handlers
from backend.app.core.events import event_bus
from backend.app.services.analysis_coordinator import AnalysisCoordinator
from backend.app.services.sandbox import start_sandbox_scheduler, stop_sandbox_scheduler

settings = get_settings()


async def _docs_disabled(request: Request) -> Response:
    """接口文档关闭时显式返回 404，避免被前端 SPA 兜底路由当成前端页面。"""
    return Response(status_code=404)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    coordinator = AnalysisCoordinator(
        events=event_bus,
        session_factory=getattr(app.state, "analysis_session_factory", SessionLocal),
        debounce_seconds=getattr(
            app.state,
            "analysis_debounce_seconds",
            settings.analysis_debounce_seconds,
        ),
    )
    app.state.analysis_coordinator = coordinator
    await coordinator.start()
    scheduler = start_sandbox_scheduler(
        engine,
        settings.seed_data_dir,
        interval_hours=settings.sandbox_auto_reset_hours,
    )
    app.state.sandbox_scheduler = scheduler
    try:
        yield
    finally:
        stop_sandbox_scheduler()
        await coordinator.stop()


def create_app(enable_docs: bool | None = None) -> FastAPI:
    """构建应用。enable_docs 为 None 时读 settings.enable_docs（公网默认关闭）。"""
    docs_enabled = settings.enable_docs if enable_docs is None else enable_docs
    app = FastAPI(
        title="织机 API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(garments_router)
    app.include_router(orders_router)
    app.include_router(scan_router)
    app.include_router(dashboard_router)
    app.include_router(events_router)
    app.include_router(analytics_router)
    app.include_router(analysis_runs_router)
    app.include_router(assistant_router)
    app.include_router(exports_router)
    app.include_router(admin_router)
    if not docs_enabled:
        for path in ("/docs", "/redoc", "/openapi.json"):
            app.add_route(path, _docs_disabled, include_in_schema=False, methods=["GET"])
    if settings.frontend_dist is not None:
        mount_frontend(app, settings.frontend_dist)
    return app


app = create_app()


def run() -> None:
    if bool(settings.ssl_certfile) != bool(settings.ssl_keyfile):
        raise ValueError("ZHIJI_SSL_CERTFILE 与 ZHIJI_SSL_KEYFILE 必须同时设置")
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        ssl_certfile=settings.ssl_certfile,
        ssl_keyfile=settings.ssl_keyfile,
    )


if __name__ == "__main__":
    run()
