from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, UploadFile, status
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.config import get_settings

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NO_STORE_PREFIXES = ("/api/v1/auth/", "/api/v1/media/", "/api/v1/alerts/stream")
_LIVE_MEDIA_RE = re.compile(r"^/api/v1/cameras/[^/]+/(preview\.jpg|live\.mjpeg)$")
_UPLOAD_CHUNK_BYTES = 64 * 1024

STRICT_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=()"


def _normalize_origin(raw: str) -> str:
    cleaned = raw.strip().rstrip("/").lower()
    if not cleaned or cleaned == "null":
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def _allowed_origins() -> set[str]:
    return {norm for raw in get_settings().cors_origin_list if (norm := _normalize_origin(raw))}


def _get_header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    target = name.lower()
    for k, v in headers:
        if k.lower() == target:
            return v.decode("latin-1")
    return None


def _has_cookie(headers: list[tuple[bytes, bytes]], cookie_name: str) -> bool:
    raw = _get_header(headers, b"cookie")
    if not raw:
        return False
    prefix = f"{cookie_name}="
    for part in raw.split(";"):
        if part.strip().startswith(prefix):
            return True
    return False


async def _send_json_error(send: Send, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"x-content-type-options", b"nosniff"),
                (b"x-frame-options", b"DENY"),
                (b"referrer-policy", b"no-referrer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class OriginCsrfMiddleware:
    """Pure ASGI CSRF guard enforcing Origin/Referer allowlist on mutating requests."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        if method in _MUTATING_METHODS:
            headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
            allowed = _allowed_origins()
            origin = _get_header(headers, b"origin")
            if origin is not None:
                norm_origin = _normalize_origin(origin)
                if not norm_origin or norm_origin not in allowed:
                    await _send_json_error(send, status.HTTP_403_FORBIDDEN, "Cross-origin request blocked")
                    return
            else:
                referer = _get_header(headers, b"referer")
                cookie_name = get_settings().session_cookie_name
                if referer is not None and _has_cookie(headers, cookie_name):
                    norm_ref = _normalize_origin(referer)
                    if not norm_ref or norm_ref not in allowed:
                        await _send_json_error(send, status.HTTP_403_FORBIDDEN, "Cross-origin request blocked")
                        return

        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware setting baseline security headers and no-store on sensitive routes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        force_no_store = path.startswith(_NO_STORE_PREFIXES) or bool(_LIVE_MEDIA_RE.match(path))

        async def _send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                keys = {k.lower() for k, _ in raw_headers}

                def _set_header(name: bytes, value: bytes) -> None:
                    nonlocal raw_headers
                    lname = name.lower()
                    if lname in keys:
                        raw_headers = [(k, value if k.lower() == lname else v) for k, v in raw_headers]
                    else:
                        raw_headers.append((name, value))
                        keys.add(lname)

                _set_header(b"x-content-type-options", b"nosniff")
                _set_header(b"x-frame-options", b"DENY")
                _set_header(b"referrer-policy", b"no-referrer")
                _set_header(b"content-security-policy", STRICT_CSP.encode("ascii"))
                _set_header(b"permissions-policy", PERMISSIONS_POLICY.encode("ascii"))
                if force_no_store:
                    _set_header(b"cache-control", b"no-store, no-cache, must-revalidate, max-age=0")
                    _set_header(b"pragma", b"no-cache")

                message["headers"] = raw_headers
            await send(message)

        await self.app(scope, receive, _send_wrapper)


async def read_upload_bounded(upload: UploadFile, max_bytes: int, label: str = "file") -> bytes:
    """Read an UploadFile in chunks, failing fast with HTTP 413 when max_bytes is exceeded."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded {label} exceeds maximum allowed size ({max_bytes} bytes)",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def read_body_bounded(request: Request, max_bytes: int, label: str = "payload") -> bytes:
    """Read raw request body in chunks, failing fast with HTTP 413 when max_bytes is exceeded."""
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Request {label} exceeds maximum allowed size ({max_bytes} bytes)",
        )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Request {label} exceeds maximum allowed size ({max_bytes} bytes)",
            )
        chunks.append(chunk)
    return b"".join(chunks)
