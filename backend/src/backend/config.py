from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[3] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_db: str = "shelfsense"
    postgres_user: str = "shelfsense"
    postgres_password: str = ""
    database_url: str = "postgresql+pg8000://shelfsense:@127.0.0.1:5432/shelfsense"
    async_database_url: str = "postgresql+asyncpg://shelfsense:@127.0.0.1:5432/shelfsense"

    session_secret: str = "dev-session-secret-replace-in-env"
    session_ttl_hours: int = 24
    session_cookie_name: str = "shelfsense_session"
    cookie_secure: bool = False

    ingest_api_key: str = "dev-ingest-key-replace-in-env"
    media_root: str = "/data/media"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173"

    demo_seed_owner_email: str = "owner@demo.shelfsense.local"
    demo_seed_owner_password: str = "DemoOwner!2026"
    demo_seed_staff_email: str = "staff@demo.shelfsense.local"
    demo_seed_staff_password: str = "DemoStaff!2026"

    app_version: str = "0.1.0"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
