from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.v1 import (
    alerts,
    analytics,
    auth,
    cameras,
    health,
    ingest,
    media,
    products,
    promotions,
    sales,
    settings as settings_router,
    shelf_references,
    stores,
    zones,
)
from backend.auth.security_middleware import OriginCsrfMiddleware, SecurityHeadersMiddleware
from backend.config import get_settings, validate_startup_secrets
from backend.logging import configure_logging, redact_secrets


def create_app() -> FastAPI:
    settings = get_settings()
    validate_startup_secrets(settings)
    secret_values = [
        settings.postgres_password,
        settings.session_secret,
        settings.ingest_api_key,
        settings.demo_seed_owner_password,
        settings.demo_seed_staff_password,
    ]
    configure_logging(level=settings.log_level, secrets=secret_values)

    app = FastAPI(
        title="ShelfSense API",
        version=settings.app_version,
        docs_url="/docs" if settings.enable_api_docs else None,
        redoc_url="/redoc" if settings.enable_api_docs else None,
        openapi_url="/openapi.json" if settings.enable_api_docs else None,
    )

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        sanitized = []
        for err in exc.errors():
            clean = {
                "loc": err.get("loc"),
                "msg": redact_secrets(str(err.get("msg", "Invalid input")), secret_values),
                "type": err.get("type"),
            }
            sanitized.append(clean)
        return JSONResponse(status_code=422, content={"detail": sanitized})
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(OriginCsrfMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(stores.router, prefix="/api/v1")
    app.include_router(cameras.router, prefix="/api/v1")
    app.include_router(zones.router, prefix="/api/v1")
    app.include_router(shelf_references.router, prefix="/api/v1")
    app.include_router(products.router, prefix="/api/v1")
    app.include_router(media.router, prefix="/api/v1")
    app.include_router(alerts.router, prefix="/api/v1")
    app.include_router(sales.router, prefix="/api/v1")
    app.include_router(promotions.router, prefix="/api/v1")
    app.include_router(analytics.router, prefix="/api/v1")
    app.include_router(settings_router.router, prefix="/api/v1")
    app.include_router(ingest.router, prefix="/api/v1")

    return app


app = create_app()
