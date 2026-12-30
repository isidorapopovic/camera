from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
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

    session_secret: str = ""
    session_ttl_hours: int = 24
    session_cookie_name: str = "shelfsense_session"
    cookie_secure: bool = False

    ingest_api_key: str = ""
    media_root: str = "/data/media"
    vision_model_path: str = ""
    vision_intra_op_threads: int = 4
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,https://localhost:8443"

    login_rate_limit_max_attempts: int = Field(
        default=8,
        validation_alias=AliasChoices("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "AUTH_LOGIN_MAX_ATTEMPTS"),
    )
    login_rate_limit_ip_max_attempts: int = 24
    login_rate_limit_window_sec: int = 60

    allowed_video_dir: str = "/app/local_clips"
    allow_local_rtsp_hosts: bool = False
    max_csv_upload_bytes: int = 5 * 1024 * 1024
    max_image_upload_bytes: int = 10 * 1024 * 1024

    demo_seed_owner_email: str = "owner@demo.shelfsense.local"
    demo_seed_owner_password: str = ""
    demo_seed_staff_email: str = "staff@demo.shelfsense.local"
    demo_seed_staff_password: str = ""

    app_env: str = "development"
    enable_api_docs: bool = False
    app_version: str = "0.1.0"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


_WEAK_SECRET_SUBSTRINGS = ("change_me", "dev-only", "secret", "placeholder", "example")


def validate_startup_secrets(settings: Settings) -> None:
    """Fail closed in production/pilot environments when core secrets are short or placeholders."""
    if settings.app_env.strip().lower() not in {"production", "pilot"}:
        return
    for name, value in (
        ("SESSION_SECRET", settings.session_secret),
        ("INGEST_API_KEY", settings.ingest_api_key),
    ):
        cleaned = (value or "").strip()
        low = cleaned.lower()
        if len(cleaned) < 32 or any(tok in low for tok in _WEAK_SECRET_SUBSTRINGS):
            raise RuntimeError(
                f"Startup refused: {name} must be at least 32 characters and not contain weak placeholder text "
                f"when APP_ENV={settings.app_env!r}."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
