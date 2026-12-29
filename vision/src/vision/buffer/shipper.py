from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timezone
from typing import Any
from uuid import UUID

import httpx

from vision.interfaces import EventBuffer
from vision.models import EventEnvelope

logger = logging.getLogger(__name__)


def envelope_to_dict(event: EventEnvelope) -> dict[str, Any]:
    occurred = event.occurred_at_utc
    if occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=timezone.utc)
    return {
        "event_id": str(event.event_id),
        "schema_version": int(event.schema_version),
        "store_id": str(event.store_id),
        "camera_id": str(event.camera_id),
        "occurred_at_utc": occurred.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source_clock_type": event.source_clock_type,
        "type": event.type,
        "payload": event.payload,
    }


@dataclass(frozen=True, slots=True)
class ShipResult:
    sent_count: int
    acked_count: int
    duplicate_count: int
    rejected_count: int
    failed_count: int
    backoff_sec: float


class EventShipper:
    """Ships buffered EventEnvelope batches to FastAPI with exponential backoff."""

    def __init__(
        self,
        buffer: EventBuffer,
        api_url: str,
        ingest_api_key: str,
        batch_size: int = 100,
        min_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        client: httpx.Client | None = None,
        timeout_sec: float = 10.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._buffer = buffer
        self._api_url = api_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {ingest_api_key}"}
        self._batch_size = max(1, batch_size)
        self._min_backoff_sec = max(0.01, float(min_backoff_sec))
        self._max_backoff_sec = max(self._min_backoff_sec, float(max_backoff_sec))
        self._backoff_sec = self._min_backoff_sec
        self._client = client or httpx.Client(timeout=timeout_sec)
        self._owns_client = client is None
        self._sleep_fn = sleep_fn

    def _record_failure(self, batch: list[EventEnvelope], reason: str) -> ShipResult:
        self._buffer.mark_failed([ev.event_id for ev in batch], reason)
        delay = self._backoff_sec
        self._backoff_sec = min(self._max_backoff_sec, self._backoff_sec * 2.0)
        logger.warning(
            "Event shipper deferred %d events (backoff=%.2fs): %s",
            len(batch),
            delay,
            reason,
        )
        return ShipResult(
            sent_count=len(batch),
            acked_count=0,
            duplicate_count=0,
            rejected_count=0,
            failed_count=len(batch),
            backoff_sec=delay,
        )

    def ship_once(self) -> ShipResult:
        batch = self._buffer.dequeue_batch(limit=self._batch_size)
        if not batch:
            return ShipResult(
                sent_count=0,
                acked_count=0,
                duplicate_count=0,
                rejected_count=0,
                failed_count=0,
                backoff_sec=self._min_backoff_sec,
            )

        body = {
            "schema_version": 1,
            "events": [envelope_to_dict(ev) for ev in batch],
        }
        try:
            resp = self._client.post(
                f"{self._api_url}/api/v1/ingest/events",
                headers=self._headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            return self._record_failure(batch, f"{type(exc).__name__}: {exc}")

        if resp.status_code == 429 or resp.status_code >= 500:
            return self._record_failure(batch, f"HTTP {resp.status_code}")

        if resp.status_code < 200 or resp.status_code >= 300:
            return self._record_failure(batch, f"HTTP {resp.status_code}")

        data = resp.json()
        accepted_ids = [UUID(x) for x in data.get("accepted", [])]
        duplicate_ids = [UUID(x) for x in data.get("duplicates", [])]
        rejected_items = data.get("rejected", [])

        to_ack = accepted_ids + duplicate_ids
        if to_ack:
            self._buffer.mark_acked(to_ack)

        for item in rejected_items:
            raw_id = item.get("event_id")
            if raw_id:
                try:
                    self._buffer.mark_failed([UUID(str(raw_id))], str(item.get("reason", "rejected")))
                except ValueError:
                    continue

        self._backoff_sec = self._min_backoff_sec
        return ShipResult(
            sent_count=len(batch),
            acked_count=len(to_ack),
            duplicate_count=len(duplicate_ids),
            rejected_count=len(rejected_items),
            failed_count=0,
            backoff_sec=self._min_backoff_sec,
        )

    def drain(self, max_attempts: int = 20, stop_on_error: bool = False) -> ShipResult:
        total_sent = 0
        total_acked = 0
        total_dup = 0
        total_rej = 0
        total_fail = 0
        last_backoff = self._min_backoff_sec

        for _ in range(max_attempts):
            if self._buffer.pending_count() == 0:
                break
            res = self.ship_once()
            total_sent += res.sent_count
            total_acked += res.acked_count
            total_dup += res.duplicate_count
            total_rej += res.rejected_count
            total_fail += res.failed_count
            last_backoff = res.backoff_sec

            if res.sent_count == 0:
                break
            if res.failed_count > 0:
                if stop_on_error:
                    break
                self._sleep_fn(res.backoff_sec)
            elif res.acked_count == 0 and res.rejected_count > 0:
                # Prevent infinite spin when only rejected events remain.
                break

        return ShipResult(
            sent_count=total_sent,
            acked_count=total_acked,
            duplicate_count=total_dup,
            rejected_count=total_rej,
            failed_count=total_fail,
            backoff_sec=last_backoff,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
