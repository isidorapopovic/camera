from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
import cv2
import numpy as np
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_ingest_key, require_role
from backend.auth.rate_limit import session_revocation_registry
from backend.auth.security import hash_session_token
from backend.auth.security_middleware import read_upload_bounded
from backend.config import get_settings
from backend.db.models import Camera, ShelfObservation, ShelfReference, Store, User, Zone
from backend.db.session import get_db
from backend.schemas.setup import CameraCreate, CameraOut, CameraUpdate, SnapshotOut
from backend.services.audit import record_audit_event
from backend.services.detector_loader import PersonDetectorUnavailableError, get_lazy_person_detector
from backend.services.live_preview import live_preview_store
from backend.services.media import (
    capture_and_save_blurred_snapshot,
    generate_synthetic_demo_frame,
    read_video_first_frame,
    validate_camera_source_ref,
    validate_image_bytes,
)

router = APIRouter(prefix="/cameras", tags=["cameras"])


def _get_store_camera(db: Session, store_id: UUID, camera_id: UUID) -> Camera:
    cam = db.execute(
        select(Camera).where(Camera.id == camera_id, Camera.store_id == store_id)
    ).scalar_one_or_none()
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")
    return cam


def _latest_snapshot_url(media_root: str, store_id: UUID, camera_id: UUID) -> str | None:
    snap_dir = Path(media_root) / "snapshots" / str(store_id)
    if not snap_dir.is_dir():
        return None
    matches = sorted(snap_dir.glob(f"{camera_id}_*.png"), reverse=True)
    if not matches:
        return None
    return f"/api/v1/media/snapshots/{matches[0].name}"


@router.get("/live-status")
def list_cameras_live_status(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Store-scoped live camera preview status, active zones, and latest shelf states."""
    settings = get_settings()
    cams = db.execute(
        select(Camera).where(Camera.store_id == user.store_id).order_by(Camera.created_at_utc)
    ).scalars().all()
    out: list[dict] = []
    for cam in cams:
        slot = live_preview_store.get(cam.id)
        age = live_preview_store.get_age_sec(cam.id)
        zones = db.execute(
            select(Zone).where(Zone.camera_id == cam.id, Zone.store_id == user.store_id, Zone.is_active.is_(True))
        ).scalars().all()
        shelf_states: dict[str, str] = {}
        zone_items: list[dict] = []
        for z in zones:
            st_val: str | None = None
            if z.zone_type == "shelf":
                latest_obs = db.execute(
                    select(ShelfObservation.state)
                    .where(ShelfObservation.zone_id == z.id)
                    .order_by(desc(ShelfObservation.observed_at_utc))
                    .limit(1)
                ).scalar_one_or_none()
                st_val = latest_obs or "unknown"
                shelf_states[str(z.id)] = st_val
            zone_items.append(
                {
                    "id": str(z.id),
                    "name": z.name,
                    "zone_type": z.zone_type,
                    "polygon_norm": z.polygon_norm,
                    "inward_vector": z.inward_vector,
                    "shelf_state": st_val,
                }
            )
        out.append(
            {
                "camera_id": str(cam.id),
                "camera_name": cam.name,
                "source_type": cam.source_type,
                "status": "online" if slot is not None else cam.status,
                "is_demo": cam.is_demo,
                "is_live": slot is not None,
                "frame_age_sec": round(age, 2) if age is not None else None,
                "preview_fps": round(slot.fps, 2) if slot is not None else None,
                "active_tracks": slot.active_tracks if slot is not None else 0,
                "last_heartbeat_utc": (
                    cam.last_heartbeat_utc.isoformat().replace("+00:00", "Z")
                    if cam.last_heartbeat_utc
                    else None
                ),
                "last_snapshot_url": _latest_snapshot_url(settings.media_root, user.store_id, cam.id),
                "zones": zone_items,
                "shelf_states": shelf_states,
            }
        )
    return out


@router.get("/{camera_id}/preview.jpg")
def get_camera_preview_jpeg(
    camera_id: UUID,
    hud: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Return latest person-blurred preview JPEG from RAM (store-scoped, never persisted)."""
    _get_store_camera(db, user.store_id, camera_id)
    jpeg = live_preview_store.get_jpeg(camera_id, hud=hud)
    if jpeg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No live preview frame available")
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{camera_id}/live.mjpeg")
async def stream_camera_live_mjpeg(
    camera_id: UUID,
    request: Request,
    hud: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Stream person-blurred MJPEG preview frames from RAM (closes on disconnect or 15s TTL)."""
    _get_store_camera(db, user.store_id, camera_id)
    initial = live_preview_store.get(camera_id)
    if initial is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No live preview frame available")

    raw_token = request.cookies.get(get_settings().session_cookie_name)
    token_hash = hash_session_token(raw_token) if raw_token else None
    boundary = "shelfsenseframe"

    async def _gen():
        last_seq = 0
        while True:
            if await request.is_disconnected():
                break
            if token_hash and session_revocation_registry.is_revoked(token_hash):
                break
            slot = live_preview_store.get(camera_id)
            if slot is None:
                break
            if slot.seq != last_seq:
                last_seq = slot.seq
                payload = slot.hud_jpeg if hud else slot.clean_jpeg
                header = (
                    f"--{boundary}\r\n"
                    "Content-Type: image/jpeg\r\n"
                    f"Content-Length: {len(payload)}\r\n\r\n"
                ).encode("ascii")
                yield header + payload + b"\r\n"
            await asyncio.sleep(0.12)

    return StreamingResponse(
        _gen(),
        media_type=f"multipart/x-mixed-replace; boundary={boundary}",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("", response_model=list[CameraOut])
def list_cameras(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Camera]:
    return list(
        db.execute(
            select(Camera).where(Camera.store_id == user.store_id).order_by(Camera.created_at_utc)
        ).scalars()
    )


@router.post("", response_model=CameraOut, status_code=status.HTTP_201_CREATED)
def create_camera(
    payload: CameraCreate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> Camera:
    store = db.get(Store, user.store_id)
    cam = Camera(
        store_id=user.store_id,
        name=payload.name.strip(),
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        credentials_env_key=payload.credentials_env_key,
        target_person_fps=payload.target_person_fps,
        shelf_check_interval_sec=payload.shelf_check_interval_sec,
        status="unknown",
        is_demo=bool(store.is_demo) if store else False,
    )
    db.add(cam)
    db.flush()
    record_audit_event(
        db,
        event_type="camera.created",
        store_id=user.store_id,
        actor_user_id=user.id,
        target_type="camera",
        target_id=cam.id,
        metadata={"name": cam.name, "source_type": cam.source_type},
        commit=False,
    )
    db.commit()
    db.refresh(cam)
    return cam


@router.get("/{camera_id}", response_model=CameraOut)
def get_camera(
    camera_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Camera:
    return _get_store_camera(db, user.store_id, camera_id)


@router.patch("/{camera_id}", response_model=CameraOut)
def update_camera(
    camera_id: UUID,
    payload: CameraUpdate,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> Camera:
    cam = _get_store_camera(db, user.store_id, camera_id)
    data = payload.model_dump(exclude_unset=True)
    if "source_ref" in data and data["source_ref"] is not None:
        try:
            data["source_ref"] = validate_camera_source_ref(cam.source_type, data["source_ref"])
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    for k, v in data.items():
        setattr(cam, k, v.strip() if isinstance(v, str) and k == "name" else v)
    record_audit_event(
        db,
        event_type="camera.updated",
        store_id=user.store_id,
        actor_user_id=user.id,
        target_type="camera",
        target_id=cam.id,
        metadata={"fields": sorted(data.keys())},
        commit=False,
    )
    db.commit()
    db.refresh(cam)
    return cam


@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_camera(
    camera_id: UUID,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> None:
    cam = _get_store_camera(db, user.store_id, camera_id)
    deleted_id = cam.id
    deleted_name = cam.name
    db.delete(cam)
    record_audit_event(
        db,
        event_type="camera.deleted",
        store_id=user.store_id,
        actor_user_id=user.id,
        target_type="camera",
        target_id=deleted_id,
        metadata={"name": deleted_name},
        commit=False,
    )
    db.commit()


def _get_snapshot_detector() -> object | None:
    return get_lazy_person_detector()


@router.post("/{camera_id}/snapshot", response_model=SnapshotOut)
async def capture_camera_snapshot(
    camera_id: UUID,
    file: UploadFile | None = File(default=None),
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> SnapshotOut:
    """Capture/upload a still frame and MANDATORILY blur detected persons before saving.

    Fails closed (HTTP 503) on non-demo stores when no ONNX person detector can run.
    """
    cam = _get_store_camera(db, user.store_id, camera_id)
    store = db.get(Store, user.store_id)
    is_demo_store = bool(cam.is_demo or (store is not None and store.is_demo))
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
        frame_bgr = decoded
    else:
        try:
            frame_bgr = read_video_first_frame(cam.source_ref)
        except PermissionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError:
            if not cam.is_demo:
                raise HTTPException(status_code=404, detail="Camera video file not found locally")
            frame_bgr = generate_synthetic_demo_frame(cam.name)
            is_synthetic = True
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    require_detector = not is_demo_store
    detector = None if (is_synthetic and is_demo_store) else _get_snapshot_detector()
    if require_detector and detector is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Person blur detector unavailable: configure valid ONNX weights via "
                "VISION_MODEL_PATH before capturing non-demo snapshots."
            ),
        )

    try:
        saved = capture_and_save_blurred_snapshot(
            media_root=settings.media_root,
            store_id=user.store_id,
            camera_id=cam.id,
            image_bgr=frame_bgr,
            detector=detector,
            is_synthetic_frame=is_synthetic,
            require_detector=require_detector,
        )
    except PersonDetectorUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return SnapshotOut(
        snapshot_url=saved["snapshot_url"],
        width=saved["width"],
        height=saved["height"],
        blurred_person_count=saved["blurred_person_count"],
        is_synthetic_frame=saved["is_synthetic_frame"],
        captured_at_utc=saved["captured_at_utc"],
    )


@router.get("/{camera_id}/config")
def get_worker_camera_config(
    camera_id: UUID,
    _: None = Depends(require_ingest_key),
    db: Session = Depends(get_db),
) -> dict:
    """Worker-only config endpoint returning camera metadata, active zones, and store thresholds."""
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")
    store = db.get(Store, cam.store_id)
    zones = db.execute(
        select(Zone).where(Zone.camera_id == cam.id, Zone.store_id == cam.store_id, Zone.is_active.is_(True))
    ).scalars().all()
    zone_ids = [z.id for z in zones]
    active_refs = (
        db.execute(
            select(ShelfReference).where(
                ShelfReference.zone_id.in_(zone_ids),
                ShelfReference.is_active.is_(True),
            )
        ).scalars().all()
        if zone_ids
        else []
    )
    return {
        "camera": {
            "id": str(cam.id),
            "store_id": str(cam.store_id),
            "name": cam.name,
            "source_type": cam.source_type,
            "source_ref": cam.source_ref,
            "credentials_env_key": cam.credentials_env_key,
            "target_person_fps": float(cam.target_person_fps),
            "shelf_check_interval_sec": cam.shelf_check_interval_sec,
        },
        "store_thresholds": {
            "dwell_stop_sec": float(store.dwell_stop_sec) if store else 3.0,
            "dwell_engaged_sec": float(store.dwell_engaged_sec) if store else 15.0,
            "save_blurred_alert_snapshots": bool(store.save_blurred_alert_snapshots) if store else True,
            "store_timezone": store.timezone if store else "UTC",
        },
        "zones": [
            {
                "zone_id": str(z.id),
                "camera_id": str(z.camera_id),
                "name": z.name,
                "zone_type": z.zone_type,
                "polygon_norm": z.polygon_norm,
                "inward_vector": z.inward_vector,
            }
            for z in zones
        ],
        "shelf_references": [
            {
                "zone_id": str(ref.zone_id),
                "reference_id": str(ref.id),
                "reference_type": ref.reference_type,
                "checksum_sha256": ref.checksum_sha256,
                "download_url": f"/api/v1/cameras/{cam.id}/references/{ref.id}/image",
            }
            for ref in active_refs
        ],
    }


@router.get("/{camera_id}/references/{reference_id}/image")
def download_worker_reference_image(
    camera_id: UUID,
    reference_id: UUID,
    _: None = Depends(require_ingest_key),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Worker-only endpoint to download a person-blurred active shelf reference PNG."""
    ref = db.execute(
        select(ShelfReference)
        .join(Zone, Zone.id == ShelfReference.zone_id)
        .where(ShelfReference.id == reference_id, Zone.camera_id == camera_id)
    ).scalar_one_or_none()
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference not found")
    path = Path(ref.image_path)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference image file missing")
    return FileResponse(path, media_type="image/png")
