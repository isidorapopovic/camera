from __future__ import annotations

import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.db.models import Store, User

SANDBOX_STORE_NAME = "Pilot Sandbox Store"
SANDBOX_OWNER_EMAIL = "sandbox@shelfsense.local"
DEFAULT_SANDBOX_OPEN_HOURS = {
    "mon": [["00:00", "23:59"]],
    "tue": [["00:00", "23:59"]],
    "wed": [["00:00", "23:59"]],
    "thu": [["00:00", "23:59"]],
    "fri": [["00:00", "23:59"]],
    "sat": [["00:00", "23:59"]],
    "sun": [["00:00", "23:59"]],
    "closed_dates": [],
}


def ensure_pilot_sandbox_store(db: Session, *, password: str) -> tuple[Store, User]:
    """Idempotently create or fetch the dedicated non-demo Pilot Sandbox Store and owner user.

    Never touches any existing is_demo=True store so real video replays stay strictly isolated.
    """
    store = db.execute(
        select(Store).where(Store.name == SANDBOX_STORE_NAME, Store.is_demo.is_(False))
    ).scalar_one_or_none()
    if store is None:
        store = Store(
            name=SANDBOX_STORE_NAME,
            timezone="Europe/Belgrade",
            event_retention_days=30,
            open_hours_json=dict(DEFAULT_SANDBOX_OPEN_HOURS),
            is_demo=False,
        )
        db.add(store)
        db.flush()

    user = db.execute(
        select(User).where(User.email == SANDBOX_OWNER_EMAIL)
    ).scalar_one_or_none()
    if user is None:
        user = User(
            store_id=store.id,
            email=SANDBOX_OWNER_EMAIL,
            password_hash=hash_password(password),
            role="owner",
            is_active=True,
        )
        db.add(user)
    else:
        user.store_id = store.id
        user.role = "owner"
        user.is_active = True
        user.password_hash = hash_password(password)

    db.commit()
    db.refresh(store)
    db.refresh(user)
    return store, user


def main() -> int:
    from backend.db.session import get_session_factory

    password = os.environ.get("PILOT_SANDBOX_OWNER_PASSWORD") or "SandboxOwner!2026"
    factory = get_session_factory()
    with factory() as db:
        store, user = ensure_pilot_sandbox_store(db, password=password)
    print(f"Ensured store='{store.name}' (id={store.id}, is_demo={store.is_demo}) owner={user.email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
