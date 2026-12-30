from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from backend.auth.dependencies import get_current_user
from backend.config import get_settings
from backend.db.models import User
from backend.services.media import resolve_store_media_path

router = APIRouter(prefix="/media", tags=["media"])


@router.get("/{bucket}/{filename}")
def get_store_media(
    bucket: str,
    filename: str,
    user: User = Depends(get_current_user),
) -> FileResponse:
    settings = get_settings()
    try:
        path = resolve_store_media_path(settings.media_root, bucket, user.store_id, filename)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found") from exc
    return FileResponse(
        path,
        media_type="image/png",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
