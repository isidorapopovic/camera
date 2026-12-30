from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.models import SecurityAuditLog
from backend.logging import redact_secrets

_SENSITIVE_META_KEYS = frozenset({"password", "password_hash", "token", "secret", "authorization", "cookie", "api_key"})


def _scrub_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    settings = get_settings()
    secrets = [
        settings.postgres_password,
        settings.session_secret,
        settings.ingest_api_key,
        settings.demo_seed_owner_password,
        settings.demo_seed_staff_password,
    ]
    cleaned: dict[str, Any] = {}
    for k, v in metadata.items():
        lk = str(k).lower()
        if lk in _SENSITIVE_META_KEYS or any(tok in lk for tok in ("password", "secret", "token")):
            cleaned[str(k)] = "[REDACTED]"
        elif isinstance(v, str):
            cleaned[str(k)] = redact_secrets(v[:256], secrets)
        elif isinstance(v, (int, float, bool)) or v is None:
            cleaned[str(k)] = v
        elif isinstance(v, list):
            cleaned[str(k)] = [redact_secrets(str(x)[:128], secrets) for x in v[:20]]
        else:
            cleaned[str(k)] = redact_secrets(str(v)[:256], secrets)
    return cleaned


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    store_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    ip_address: str | None = None,
    target_type: str | None = None,
    target_id: str | UUID | None = None,
    metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> SecurityAuditLog:
    row = SecurityAuditLog(
        store_id=store_id,
        actor_user_id=actor_user_id,
        event_type=event_type[:64],
        ip_address=ip_address[:64] if ip_address else None,
        target_type=target_type[:64] if target_type else None,
        target_id=str(target_id)[:128] if target_id is not None else None,
        metadata_json=_scrub_metadata(metadata),
        created_at_utc=datetime.now(tz=timezone.utc),
    )
    db.add(row)
    if commit:
        db.commit()
    return row


def list_audit_logs(
    db: Session,
    *,
    store_id: UUID,
    limit: int = 50,
    offset: int = 0,
    event_type: str | None = None,
) -> dict[str, Any]:
    conds = [SecurityAuditLog.store_id == store_id]
    if event_type:
        conds.append(SecurityAuditLog.event_type == event_type)
    total = int(db.scalar(select(func.count(SecurityAuditLog.id)).where(*conds)) or 0)
    rows = (
        db.execute(
            select(SecurityAuditLog)
            .where(*conds)
            .order_by(SecurityAuditLog.created_at_utc.desc())
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": str(r.id),
                "store_id": str(r.store_id) if r.store_id else None,
                "actor_user_id": str(r.actor_user_id) if r.actor_user_id else None,
                "event_type": r.event_type,
                "ip_address": r.ip_address,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "metadata_json": r.metadata_json,
                "created_at_utc": r.created_at_utc.isoformat().replace("+00:00", "Z"),
            }
            for r in rows
        ],
    }
