from __future__ import annotations

from typing import Literal
from uuid import UUID

import cv2
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.auth.security_middleware import read_upload_bounded
from backend.config import get_settings
from backend.db.models import Camera, Store, User, Zone
from backend.db.session import get_db
from backend.schemas.alerts import ShelfReferenceOut
from backend.services.detector_loader import PersonDetectorUnavailableError, get_lazy_person_detector
from backend.services.media import (
    generate_synthetic_shelf_reference_frame,
    read_video_first_frame,
    validate_image_bytes,
)
from backend.services.shelf_references import (
    list_active_shelf_references,
    reference_public_url,
    save_shelf_reference,
)

router = APIRouter(prefix="/zones", tags=["shelf-references"])


def _get_reference_detector() -> object | None:
    return get_lazy_person_detector()


def _get_store_zone(db: Session, store_id: UUID, zone_id: UUID) -> Zone:
    zone = db.execute(
        select(Zone).where(Zone.id == zone_id, Zone.store_id == store_id)
    ).scalar_one_or_none()
    if zone is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Zone not found")
    return zone


@router.get("/{zone_id}/references", response_model=list[ShelfReferenceOut])
def get_zone_references(
    zone_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ShelfReferenceOut]:
    _get_store_zone(db, user.store_id, zone_id)
    refs = list_active_shelf_references(db, store_id=user.store_id, zone_id=zone_id)
    return [
        ShelfReferenceOut(
            id=ref.id,
            zone_id=ref.zone_id,
            reference_type=ref.reference_type,  # type: ignore[arg-type]
            image_url=reference_public_url(ref),
            checksum_sha256=ref.checksum_sha256,
            captured_at_utc=ref.captured_at_utc,
            is_active=ref.is_active,
        )
        for ref in refs
    ]


@router.post("/{zone_id}/references", response_model=ShelfReferenceOut, status_code=status.HTTP_201_CREATED)
async def create_zone_reference(
    zone_id: UUID,
    reference_type: Literal["full", "empty"] = Form(...),
    file: UploadFile | None = File(default=None),
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> ShelfReferenceOut:
    zone = _get_store_zone(db, user.store_id, zone_id)
    if zone.zone_type != "shelf":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Shelf references can only be captured for shelf zones",
        )
    cam = db.get(Camera, zone.camera_id)
    if cam is None or cam.store_id != user.store_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")

    settings = get_settings()
    is_synthetic = False
    if file is not None:
        raw = await read_upload_bounded(file, settings.max_image_upload_bytes, label="image")
        try:
            validate_image_bytes(raw, allowed_formats=frozenset({"png", "jpeg"}))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        arr = np.frombuffer(raw, dtype=np.uint8)
        decoded = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if decoded is None:
            raise HTTPException(status_code=422, detail="Uploaded file could not be decoded as an image")
        image_bgr = decoded
    else:
        try:
            image_bgr = read_video_first_frame(cam.source_ref)
        except PermissionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError:
            if not cam.is_demo:
                raise HTTPException(status_code=404, detail="Camera video file not found locally")
            image_bgr = generate_synthetic_shelf_reference_frame(cam.name, reference_type)
            is_synthetic = True
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    store = db.get(Store, user.store_id)
    is_demo_store = bool(cam.is_demo or (store is not None and store.is_demo))
    require_detector = not is_demo_store
    detector = None if (is_synthetic and is_demo_store) else _get_reference_detector()
    if require_detector and detector is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Person blur detector unavailable: configure valid ONNX weights via "
                "VISION_MODEL_PATH before capturing non-demo shelf references."
            ),
        )

    try:
        ref, saved = save_shelf_reference(
            db,
            media_root=settings.media_root,
            store_id=user.store_id,
            camera=cam,
            zone=zone,
            reference_type=reference_type,
            user_id=user.id,
            image_bgr=image_bgr,
            detector=detector,
            is_synthetic_frame=is_synthetic,
            require_detector=require_detector,
        )
    except PersonDetectorUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return ShelfReferenceOut(
        id=ref.id,
        zone_id=ref.zone_id,
        reference_type=ref.reference_type,  # type: ignore[arg-type]
        image_url=saved["url"],
        checksum_sha256=ref.checksum_sha256,
        captured_at_utc=ref.captured_at_utc,
        is_active=ref.is_active,
        blurred_person_count=saved["blurred_person_count"],
        is_synthetic_frame=saved["is_synthetic_frame"],
    )
