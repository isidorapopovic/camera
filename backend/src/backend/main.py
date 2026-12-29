from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.v1 import auth, health, stores
from backend.auth.dependencies import require_ingest_key
from backend.config import get_settings
from backend.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        secrets=[
            settings.postgres_password,
            settings.session_secret,
            settings.ingest_api_key,
            settings.demo_seed_owner_password,
            settings.demo_seed_staff_password,
        ],
    )

    app = FastAPI(title="ShelfSense API", version=settings.app_version)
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

    @app.post("/api/v1/ingest/ping", tags=["ingest"])
    def ingest_ping(_: None = Depends(require_ingest_key)) -> dict[str, bool]:
        return {"ok": True}

    return app


app = create_app()
