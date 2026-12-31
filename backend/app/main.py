from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.api.analysis_runs import router as analysis_runs_router
from backend.app.api.analytics import router as analytics_router
from backend.app.api.assistant import router as assistant_router
from backend.app.api.dashboard import router as dashboard_router
from backend.app.api.events import router as events_router
from backend.app.api.garments import router as garments_router
from backend.app.core.frontend import mount_frontend
from backend.app.api.exports import router as exports_router
from backend.app.api.health import router as health_router
from backend.app.api.orders import router as orders_router
from backend.app.api.scan import router as scan_router
from backend.app.core.config import get_settings
from backend.app.core.database import SessionLocal
from backend.app.core.errors import register_exception_handlers
from backend.app.core.events import event_bus
from backend.app.services.analysis_coordinator import AnalysisCoordinator

settings = get_settings()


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
    try:
        yield
    finally:
        await coordinator.stop()


app = FastAPI(title="织机 API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
register_exception_handlers(app)
app.include_router(health_router)
app.include_router(garments_router)
app.include_router(orders_router)
app.include_router(scan_router)
app.include_router(dashboard_router)
app.include_router(events_router)
app.include_router(analytics_router)
app.include_router(analysis_runs_router)
app.include_router(assistant_router)
app.include_router(exports_router)
if settings.frontend_dist is not None:
    mount_frontend(app, settings.frontend_dist)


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
