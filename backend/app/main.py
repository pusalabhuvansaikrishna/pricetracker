"""FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import alerts, dashboard, products
from app.api import settings as settings_api
from app.config import Settings, get_settings
from app.container import Container, build_container
from app.logging_config import configure_logging
from app.providers.base import ProviderError
from app.services.tracking import ensure_marketplaces

log = logging.getLogger(__name__)

ERROR_STATUS = {
    "unsupported_marketplace": 422,
    "invalid_url": 422,
    "not_found": 404,
    "rate_limited": 429,
    "access_blocked": 502,
    "network": 502,
    "parse_error": 502,
    "configuration": 503,
}


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        c = app.state.container
        if c.config is not None:
            c.apply_settings(c.config.effective())  # values saved from the Settings page
        with c.db.session_factory() as db:
            ensure_marketplaces(db, c.registry)
            db.commit()
        if c.settings.scheduler_enabled:
            c.scheduler.start()
        else:
            log.info("scheduler disabled (SCHEDULER_ENABLED=false)")
        try:
            yield
        finally:
            c.close()

    app = FastAPI(title="Price Tracker API", version="1.0.0", lifespan=lifespan)
    app.state.container = container or build_container(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(ProviderError)
    async def provider_error_handler(_: Request, exc: ProviderError):
        status = ERROR_STATUS.get(exc.error_type, 502)
        headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else None
        return JSONResponse(status_code=status, content={"detail": exc.message, "error_type": exc.error_type}, headers=headers)

    @app.get("/api/health", tags=["meta"])
    def health():
        c: Container = app.state.container
        db_ok = True
        try:
            with c.db.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001
            db_ok = False
        body = {
            "status": "ok" if db_ok else "degraded",
            "database": db_ok,
            "scheduler_running": c.scheduler.started,
            "email_configured": c.settings.smtp_configured,
            "default_recipient_configured": bool(c.settings.default_recipients),
        }
        return JSONResponse(status_code=200 if db_ok else 503, content=body)

    app.include_router(products.router)
    app.include_router(alerts.router)
    app.include_router(dashboard.router)
    app.include_router(settings_api.router)
    return app

