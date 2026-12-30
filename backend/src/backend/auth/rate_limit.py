from __future__ import annotations

import math
import threading
import time
from collections import deque


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window login rate limiter (per-account + per-IP)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float, window_sec: float) -> deque[float]:
        dq = self._buckets.get(key)
        if dq is None:
            return deque()
        cutoff = now - window_sec
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if not dq:
            self._buckets.pop(key, None)
        return dq

    def check(
        self,
        *,
        account_key: str,
        ip_key: str,
        max_account_attempts: int,
        max_ip_attempts: int,
        window_sec: int,
    ) -> int | None:
        """Return Retry-After seconds if rate-limited, else None."""
        now = time.monotonic()
        retry_after = 0
        with self._lock:
            for key, limit in ((f"acct:{account_key}", max_account_attempts), (f"ip:{ip_key}", max_ip_attempts)):
                if limit <= 0:
                    continue
                dq = self._prune(key, now, float(window_sec))
                if len(dq) >= limit:
                    wait = max(1, math.ceil(window_sec - (now - dq[0])))
                    retry_after = max(retry_after, wait)
        return retry_after or None

    def record_failure(self, *, account_key: str, ip_key: str, window_sec: int) -> None:
        now = time.monotonic()
        with self._lock:
            for key in (f"acct:{account_key}", f"ip:{ip_key}"):
                dq = self._prune(key, now, float(window_sec))
                dq.append(now)
                self._buckets[key] = dq

    def record_success(self, *, account_key: str) -> None:
        with self._lock:
            self._buckets.pop(f"acct:{account_key}", None)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class SessionRevocationRegistry:
    """In-memory short-lived registry of logged-out session token hashes for active SSE/MJPEG streams."""

    def __init__(self, ttl_sec: float = 86400.0) -> None:
        self._lock = threading.Lock()
        self._revoked: dict[str, float] = {}
        self._ttl_sec = ttl_sec

    def _prune(self, now: float) -> None:
        expired = [k for k, ts in self._revoked.items() if now - ts > self._ttl_sec]
        for k in expired:
            self._revoked.pop(k, None)

    def revoke(self, token_hash: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._revoked[token_hash] = now

    def is_revoked(self, token_hash: str) -> bool:
        now = time.monotonic()
        with self._lock:
            ts = self._revoked.get(token_hash)
            if ts is None:
                return False
            if now - ts > self._ttl_sec:
                self._revoked.pop(token_hash, None)
                return False
            return True

    def reset(self) -> None:
        with self._lock:
            self._revoked.clear()


login_rate_limiter = LoginRateLimiter()
session_revocation_registry = SessionRevocationRegistry()
