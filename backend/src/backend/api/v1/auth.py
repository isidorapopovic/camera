from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user
from backend.auth.security import generate_session_token, hash_session_token, verify_password
from backend.config import get_settings
from backend.db.models import User, UserSession
from backend.db.session import get_db

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: UUID
    store_id: UUID
    email: str
    role: str
    is_active: bool


@router.post("/login", response_model=UserOut)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> UserOut:
    settings = get_settings()
    email_norm = payload.email.strip().lower()
    user = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    now = datetime.now(tz=timezone.utc)
    raw_token = generate_session_token()
    sess = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        created_at_utc=now,
        expires_at_utc=now + timedelta(hours=settings.session_ttl_hours),
    )
    user.last_login_utc = now
    db.add(sess)
    db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )
    return UserOut(id=user.id, store_id=user.store_id, email=user.email, role=user.role, is_active=user.is_active)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    if raw_token:
        token_hash = hash_session_token(raw_token)
        db.execute(delete(UserSession).where(UserSession.token_hash == token_hash))
        db.commit()
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(id=user.id, store_id=user.store_id, email=user.email, role=user.role, is_active=user.is_active)
