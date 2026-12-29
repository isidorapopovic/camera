from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.db.models import Camera, ShelfHysteresisState, ShelfReference, Zone
from backend.services.media import save_blurred_media


def reference_public_url(ref: ShelfReference) -> str:
    filename = Path(ref.image_path).name
    return f"/api/v1/media/references/{filename}"


def list_active_shelf_references(db: Session, *, store_id: UUID, zone_id: UUID) -> list[ShelfReference]:
    return list(
        db.execute(
            select(ShelfReference)
            .join(Zone, Zone.id == ShelfReference.zone_id)
            .where(
                ShelfReference.zone_id == zone_id,
                Zone.store_id == store_id,
                ShelfReference.is_active.is_(True),
            )
            .order_by(ShelfReference.reference_type)
        ).scalars()
    )


def save_shelf_reference(
    db: Session,
    *,
    media_root: str | Path,
    store_id: UUID,
    camera: Camera,
    zone: Zone,
    reference_type: Literal["full", "empty"],
    user_id: UUID,
    image_bgr: NDArray[np.uint8],
    detector: object | None = None,
    is_synthetic_frame: bool = False,
    require_detector: bool = False,
) -> tuple[ShelfReference, dict]:
    """Blur persons before disk write, deactivate prior ref of same type, and clear false-alarm cooldown."""
    now = datetime.now(tz=timezone.utc)
    ts_slug = now.strftime("%Y%m%dT%H%M%S%fZ")
    filename = f"{zone.id}_{reference_type}_{ts_slug}.png"

    saved = save_blurred_media(
        media_root=media_root,
        bucket="references",
        store_id=store_id,
        filename=filename,
        image_bgr=image_bgr,
        detector=detector,
        is_synthetic_frame=is_synthetic_frame,
        require_detector=require_detector,
    )

    db.execute(
        update(ShelfReference)
        .where(
            ShelfReference.zone_id == zone.id,
            ShelfReference.reference_type == reference_type,
            ShelfReference.is_active.is_(True),
        )
        .values(is_active=False)
    )
    ref = ShelfReference(
        zone_id=zone.id,
        reference_type=reference_type,
        image_path=saved["file_path"],
        checksum_sha256=saved["checksum_sha256"],
        captured_by_user_id=user_id,
        captured_at_utc=saved["captured_at_utc"],
        is_active=True,
    )
    db.add(ref)

    state = db.get(ShelfHysteresisState, zone.id)
    if state is not None:
        state.cooldown_until_utc = None
        state.cooldown_alert_type = None
        state.pending_alert_type = None
        state.open_count = 0
        state.updated_at_utc = now

    db.commit()
    db.refresh(ref)
    return ref, saved
