from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user
from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry
from backend.auth.security import generate_session_token, hash_password, hash_session_token, verify_password
from backend.config import get_settings
from backend.db.models import User, UserSession
from backend.db.session import get_db
from backend.services.audit import record_audit_event

router = APIRouter(prefix="/auth", tags=["auth"])

_DUMMY_ARGON2_HASH = hash_password("shelfsense-uniform-timing-dummy-value")


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def _is_https_request(request: Request, cookie_secure_flag: bool) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return bool(cookie_secure_flag or proto == "https" or request.url.scheme == "https")


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    id: UUID
    store_id: UUID
    email: str
    role: str
    is_active: bool


@router.post("/login", response_model=UserOut)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> UserOut:
    settings = get_settings()
    email_norm = payload.email.strip().lower()
    ip_addr = _client_ip(request)

    retry_after = login_rate_limiter.check(
        account_key=email_norm,
        ip_key=ip_addr,
        max_account_attempts=settings.login_rate_limit_max_attempts,
        max_ip_attempts=settings.login_rate_limit_ip_max_attempts,
        window_sec=settings.login_rate_limit_window_sec,
    )
    if retry_after is not None:
        user_rl = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
        record_audit_event(
            db,
            event_type="auth.login_rate_limited",
            store_id=user_rl.store_id if user_rl else None,
            actor_user_id=user_rl.id if user_rl else None,
            ip_address=ip_addr,
            target_type="user",
            target_id=user_rl.id if user_rl else None,
            metadata={"retry_after_sec": retry_after},
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
    if user is None:
        verify_password(payload.password, _DUMMY_ARGON2_HASH)
        login_rate_limiter.record_failure(
            account_key=email_norm,
            ip_key=ip_addr,
            window_sec=settings.login_rate_limit_window_sec,
        )
        record_audit_event(
            db,
            event_type="auth.login_failed",
            store_id=None,
            ip_address=ip_addr,
            target_type="user",
            metadata={"reason": "unknown_email"},
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    if not user.is_active or not verify_password(payload.password, user.password_hash):
        login_rate_limiter.record_failure(
            account_key=email_norm,
            ip_key=ip_addr,
            window_sec=settings.login_rate_limit_window_sec,
        )
        record_audit_event(
            db,
            event_type="auth.login_failed",
            store_id=user.store_id,
            actor_user_id=user.id,
            ip_address=ip_addr,
            target_type="user",
            target_id=user.id,
            metadata={"reason": "bad_credentials_or_inactive"},
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    login_rate_limiter.record_success(account_key=email_norm)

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
    record_audit_event(
        db,
        event_type="auth.login_success",
        store_id=user.store_id,
        actor_user_id=user.id,
        ip_address=ip_addr,
        target_type="user",
        target_id=user.id,
        commit=False,
    )
    db.commit()

    is_https = _is_https_request(request, settings.cookie_secure)
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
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
        sess = db.execute(select(UserSession).where(UserSession.token_hash == token_hash)).scalar_one_or_none()
        actor = db.get(User, sess.user_id) if sess is not None else None
        session_revocation_registry.revoke(token_hash)
        db.execute(delete(UserSession).where(UserSession.token_hash == token_hash))
        if actor is not None:
            record_audit_event(
                db,
                event_type="auth.logout",
                store_id=actor.store_id,
                actor_user_id=actor.id,
                ip_address=_client_ip(request),
                target_type="user",
                target_id=actor.id,
                commit=False,
            )
        db.commit()
    is_https = _is_https_request(request, settings.cookie_secure)
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https,
    )
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(id=user.id, store_id=user.store_id, email=user.email, role=user.role, is_active=user.is_active)
