from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

_URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@")


def redact_secrets(text: str, secrets: list[str]) -> str:
    redacted = _URL_CREDS_RE.sub(r"\1***:***@", text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: list[str] | None = None) -> None:
        super().__init__()
        self._secrets = [s for s in (secrets or []) if s]

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            # Preserve the 5-tuple args uvicorn.logging.AccessFormatter expects.
            if isinstance(record.msg, str):
                record.msg = redact_secrets(record.msg, self._secrets)
            record.args = tuple(
                redact_secrets(arg, self._secrets) if isinstance(arg, str) else arg
                for arg in record.args
            )
            return True
        msg = record.getMessage()
        record.msg = redact_secrets(msg, self._secrets)
        record.args = ()
        return True


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp_utc": datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "service": "backend",
            "logger": record.name,
            "message": record.getMessage(),
        }
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO", secrets: list[str] | None = None) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    redactor = SecretRedactingFilter(secrets=secrets)
    handler.addFilter(redactor)
    root.handlers = [handler]

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        if redactor not in uv_logger.filters:
            uv_logger.addFilter(redactor)
