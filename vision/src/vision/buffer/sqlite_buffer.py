from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from vision.models import EventEnvelope


def _format_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(raw: str) -> datetime:
    cleaned = raw.replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class SqliteEventBuffer:
    """Durable SQLite WAL offline event buffer implementing EventBuffer protocol."""

    def __init__(self, db_path: Path | str, max_rows: int = 500_000) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._max_rows = max(1, max_rows)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self._db_path),
            timeout=5.0,
            check_same_thread=False,
        )
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=FULL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS buffered_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    schema_version INTEGER NOT NULL,
                    store_id TEXT NOT NULL,
                    camera_id TEXT NOT NULL,
                    occurred_at_utc TEXT NOT NULL,
                    source_clock_type TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    enqueued_at_utc TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_buffered_events_order ON buffered_events (retry_count, seq)"
            )
            self._conn.commit()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def enqueue(self, event: EventEnvelope) -> None:
        enqueued_at = _format_utc(datetime.now(tz=timezone.utc))
        payload_json = json.dumps(event.payload, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO buffered_events (
                    event_id,
                    schema_version,
                    store_id,
                    camera_id,
                    occurred_at_utc,
                    source_clock_type,
                    event_type,
                    payload_json,
                    enqueued_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(event.event_id),
                    int(event.schema_version),
                    str(event.store_id),
                    str(event.camera_id),
                    _format_utc(event.occurred_at_utc),
                    event.source_clock_type,
                    event.type,
                    payload_json,
                    enqueued_at,
                ),
            )
            count_row = self._conn.execute("SELECT COUNT(*) FROM buffered_events").fetchone()
            total = int(count_row[0]) if count_row else 0
            if total > self._max_rows:
                overflow = total - self._max_rows
                self._conn.execute(
                    """
                    DELETE FROM buffered_events
                    WHERE seq IN (
                        SELECT seq FROM buffered_events ORDER BY seq ASC LIMIT ?
                    )
                    """,
                    (overflow,),
                )
            self._conn.commit()

    def dequeue_batch(self, limit: int = 100) -> list[EventEnvelope]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    event_id,
                    schema_version,
                    store_id,
                    camera_id,
                    occurred_at_utc,
                    source_clock_type,
                    event_type,
                    payload_json
                FROM buffered_events
                ORDER BY retry_count ASC, seq ASC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [
            EventEnvelope(
                event_id=UUID(row[0]),
                schema_version=int(row[1]),
                store_id=UUID(row[2]),
                camera_id=UUID(row[3]),
                occurred_at_utc=_parse_utc(row[4]),
                source_clock_type=row[5],
                type=row[6],
                payload=json.loads(row[7]),
            )
            for row in rows
        ]

    def mark_acked(self, event_ids: Sequence[UUID]) -> None:
        if not event_ids:
            return
        ids = [str(eid) for eid in event_ids]
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            self._conn.execute(
                f"DELETE FROM buffered_events WHERE event_id IN ({placeholders})",
                ids,
            )
            self._conn.commit()

    def mark_failed(self, event_ids: Sequence[UUID], error: str) -> None:
        if not event_ids:
            return
        ids = [str(eid) for eid in event_ids]
        placeholders = ",".join("?" for _ in ids)
        truncated_error = error[:512]
        with self._lock:
            self._conn.execute(
                f"""
                UPDATE buffered_events
                SET retry_count = retry_count + 1,
                    last_error = ?
                WHERE event_id IN ({placeholders})
                """,
                [truncated_error, *ids],
            )
            self._conn.commit()

    def pending_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM buffered_events").fetchone()
            return int(row[0]) if row else 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
