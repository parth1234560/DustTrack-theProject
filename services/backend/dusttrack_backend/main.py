"""DustTrack backend API (FastAPI)."""

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool

from . import __version__
from .core.config import Settings, get_settings
from .core.container import build_container
from .core.errors import register_error_handlers
from .core.logging import configure_logging
from .repositories.seed import seed_demo_data
from .routes import inspections, segments, system

logger = logging.getLogger("dusttrack_backend")
API_PREFIX = "/api"
STALE_SWEEP_SECONDS = 60


def create_app(settings: Settings | None = None, **container_overrides) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.log_level)
    container = build_container(settings, **container_overrides)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container.db.initialize()
        if settings.seed_demo_data:
            seed_demo_data(settings, container.segments, container.users)
        container.inspection_service.recover_stale()

        async def sweep():
            while True:
                await asyncio.sleep(STALE_SWEEP_SECONDS)
                try:
                    await run_in_threadpool(container.inspection_service.recover_stale)
                except Exception:
                    logger.exception("Stale inspection sweep failed")

        sweeper = asyncio.create_task(sweep())
        logger.info("Backend started (env=%s, repository=%s, storage=%s, auth=%s, ai=%s)", settings.app_env,
                    settings.repository_backend, settings.storage_backend, settings.auth_mode,
                    settings.ai_service_url)
        yield
        sweeper.cancel()
        logger.info("Backend shutting down")

    app = FastAPI(
        title="DustTrack Backend API",
        version=__version__,
        description="Road-dust inspection and cleaning-priority API. AI output is a visual assessment, "
                    "not a pollution measurement; supervisor review is required.",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    register_error_handlers(app)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST", "PUT"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path != f"{API_PREFIX}/health":
            logger.info("request", extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,  # path only: query strings are not logged
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            })
        return response

    for router in (system.router, segments.router, inspections.router):
        app.include_router(router, prefix=API_PREFIX)
    return app
# Run with: uvicorn --factory dusttrack_backend.main:create_app
