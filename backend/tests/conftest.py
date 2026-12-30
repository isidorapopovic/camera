from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def _load_dotenv_if_present() -> None:
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def _host_pg8000_url(db_name: str | None = None) -> str:
    _load_dotenv_if_present()
    user = os.environ.get("POSTGRES_USER", "shelfsense")
    pwd = os.environ.get("POSTGRES_PASSWORD", "ShelfSenseLocalDb2026")
    target_db = db_name or os.environ.get("POSTGRES_DB", "shelfsense")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql+pg8000://{user}:{pwd}@{host}:{port}/{target_db}"


def _ensure_test_database() -> str:
    test_db = "shelfsense_test"
    admin_url = _host_pg8000_url()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": test_db},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{test_db}"'))
    finally:
        admin_engine.dispose()
    return _host_pg8000_url(test_db)


def make_alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


@pytest.fixture(scope="session")
def test_db_url() -> str:
    from backend.config import get_settings
    from backend.db.session import get_engine

    url = _ensure_test_database()
    # Point backend settings at the isolated test database for API tests.
    os.environ["DATABASE_URL"] = url
    parsed = urlparse(url)
    async_url = urlunparse(parsed._replace(scheme="postgresql+asyncpg"))
    os.environ["ASYNC_DATABASE_URL"] = async_url
    get_settings.cache_clear()
    get_engine.cache_clear()
    return url


@pytest.fixture(scope="session")
def db_engine(test_db_url: str) -> Generator[Engine, None, None]:
    cfg = make_alembic_config(test_db_url)
    command.upgrade(cfg, "head")
    engine = create_engine(test_db_url, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Each test runs inside a rolled-back outer transaction or clean tables."""
    SessionLocal = sessionmaker(bind=db_engine, expire_on_commit=False, future=True)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def clean_db(db_engine: Engine) -> Generator[Session, None, None]:
    """Truncates all application tables before yielding a fresh session."""
    from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry

    login_rate_limiter.reset()
    session_revocation_registry.reset()
    table_names = [
        "security_audit_log",
        "user_session",
        "promotion_suggestion",
        "sales_line",
        "sales_transaction",
        "sales_import_batch",
        "alert",
        "shelf_observation",
        "dwell_event",
        "visit_event",
        "shelf_hysteresis_state",
        "shelf_reference",
        "zone_product",
        "product",
        "zone",
        "camera",
        "hourly_zone_metric",
        "hourly_store_metric",
        '"user"',
        "store",
    ]
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {', '.join(table_names)} RESTART IDENTITY CASCADE"))
    SessionLocal = sessionmaker(bind=db_engine, expire_on_commit=False, future=True)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
