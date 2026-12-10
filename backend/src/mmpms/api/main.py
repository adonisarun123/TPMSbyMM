import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from mmpms.api.routers import (
    admin,
    calls,
    notifications,
    privacy,
    public,
    realtime,
    reports,
    staff,
    templates,
    webhooks,
)
from mmpms.config import get_settings
from mmpms.context import RequestInfo, request_info
from mmpms.db import get_engine
from mmpms.errors import DomainError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# Our own request log replaces uvicorn's (run with --no-access-log): uvicorn logs the query string,
# where Exotel puts our webhook token and patients' phone numbers.
access_log = logging.getLogger("mmpms.access")


def _client_ip(request: Request) -> str | None:
    # Behind the load balancer the real client is the last address it appended.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else None


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    listener = asyncio.create_task(realtime.hub.listen())
    try:
        yield
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Hospital Omnichannel PMS API",
        version="0.2.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.is_dev else None,
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH"], allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def capture_request_info(request: Request, call_next):  # type: ignore[no-untyped-def]
        ip = _client_ip(request)
        token = request_info.set(RequestInfo(ip=ip, user_agent=request.headers.get("user-agent")))
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            request_info.reset(token)
            # The path only: never the query string, which can carry tokens and phone numbers.
            access_log.info('%s "%s %s" %s %.0fms', ip or "-", request.method, request.url.path, status,
                            (time.perf_counter() - started) * 1000)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": exc.message}})

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def ready() -> dict[str, str]:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(public.router)
    app.include_router(staff.router)
    app.include_router(calls.router)
    app.include_router(admin.router)
    app.include_router(privacy.public_router)
    app.include_router(privacy.staff_router)
    app.include_router(reports.router)
    app.include_router(templates.router)
    app.include_router(notifications.router)
    app.include_router(realtime.router)
    app.include_router(webhooks.router)
    if settings.is_dev:
        from mmpms.api.routers import dev

        app.include_router(dev.router)
    return app


app = create_app()
