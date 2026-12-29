from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.db.models import DwellEvent, ShelfObservation, Store, VisitEvent

_PURGEABLE_MEDIA_BUCKETS = ("snapshots", "alerts")


@dataclass(slots=True)
class StoreRetentionStats:
    store_id: UUID
    store_name: str
    retention_days: int
    cutoff_utc: str
    is_demo: bool
    visit_events_deleted: int = 0
    dwell_events_deleted: int = 0
    shelf_observations_deleted: int = 0
    media_files_deleted: int = 0


@dataclass(slots=True)
class RetentionReport:
    executed_at_utc: str
    dry_run: bool
    include_demo: bool
    stores: list[StoreRetentionStats] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "executed_at_utc": self.executed_at_utc,
            "dry_run": self.dry_run,
            "include_demo": self.include_demo,
            "stores": [
                {**asdict(s), "store_id": str(s.store_id)}
                for s in self.stores
            ],
        }


def _resolve_purgeable_media_ref(media_root: Path, store_id: UUID, api_path: str | None) -> Path | None:
    if not api_path:
        return None
    parts = [p for p in api_path.split("/") if p]
    # Expected form: /api/v1/media/<bucket>/<filename>
    if len(parts) < 2:
        return None
    bucket, filename = parts[-2], parts[-1]
    if bucket not in _PURGEABLE_MEDIA_BUCKETS:
        return None
    if ".." in filename or "/" in filename or "\\" in filename:
        return None
    allowed_dir = (media_root / bucket / str(store_id)).resolve()
    candidate = (allowed_dir / filename).resolve()
    if not candidate.is_relative_to(allowed_dir):
        return None
    return candidate


def _batched_delete(
    db: Session,
    model: type[VisitEvent] | type[DwellEvent] | type[ShelfObservation],
    *,
    store_id: UUID,
    time_col,
    cutoff_utc: datetime,
    dry_run: bool,
    batch_size: int,
) -> int:
    total = 0
    if dry_run:
        rows = db.execute(
            select(model.id).where(model.store_id == store_id, time_col < cutoff_utc)
        ).scalars().all()
        return len(rows)

    while True:
        ids = db.execute(
            select(model.id)
            .where(model.store_id == store_id, time_col < cutoff_utc)
            .limit(batch_size)
        ).scalars().all()
        if not ids:
            break
        db.execute(delete(model).where(model.id.in_(ids)))
        total += len(ids)
    return total


def run_retention_purge(
    db: Session,
    media_root: Path,
    *,
    now_utc: datetime | None = None,
    dry_run: bool = False,
    include_demo: bool = False,
    batch_size: int = 1000,
) -> RetentionReport:
    """Purge raw events and expired blurred snapshots/alert crops while preserving aggregates & references."""
    now = (now_utc or datetime.now(tz=timezone.utc)).astimezone(timezone.utc)
    report = RetentionReport(
        executed_at_utc=now.isoformat().replace("+00:00", "Z"),
        dry_run=dry_run,
        include_demo=include_demo,
    )

    stmt = select(Store).order_by(Store.created_at_utc)
    if not include_demo:
        stmt = stmt.where(Store.is_demo.is_(False))
    stores = db.execute(stmt).scalars().all()

    for store in stores:
        cutoff = now - timedelta(days=int(store.event_retention_days))
        cutoff_epoch = cutoff.timestamp()
        stats = StoreRetentionStats(
            store_id=store.id,
            store_name=store.name,
            retention_days=int(store.event_retention_days),
            cutoff_utc=cutoff.isoformat().replace("+00:00", "Z"),
            is_demo=store.is_demo,
        )

        # Gather referenced alert crop files before deleting old shelf_observation rows.
        files_to_delete: set[Path] = set()
        obs_paths = db.execute(
            select(ShelfObservation.blurred_snapshot_path).where(
                ShelfObservation.store_id == store.id,
                ShelfObservation.observed_at_utc < cutoff,
                ShelfObservation.blurred_snapshot_path.is_not(None),
            )
        ).scalars().all()
        for api_path in obs_paths:
            resolved = _resolve_purgeable_media_ref(media_root, store.id, api_path)
            if resolved is not None and resolved.is_file():
                files_to_delete.add(resolved)

        # Scan aged files in snapshots/ and alerts/ ONLY (never references/).
        for bucket in _PURGEABLE_MEDIA_BUCKETS:
            bucket_dir = (media_root / bucket / str(store.id)).resolve()
            if not bucket_dir.is_dir():
                continue
            for entry in bucket_dir.iterdir():
                if not entry.is_file():
                    continue
                if entry.resolve().is_relative_to(bucket_dir) and entry.stat().st_mtime < cutoff_epoch:
                    files_to_delete.add(entry.resolve())

        stats.visit_events_deleted = _batched_delete(
            db,
            VisitEvent,
            store_id=store.id,
            time_col=VisitEvent.occurred_at_utc,
            cutoff_utc=cutoff,
            dry_run=dry_run,
            batch_size=batch_size,
        )
        stats.dwell_events_deleted = _batched_delete(
            db,
            DwellEvent,
            store_id=store.id,
            time_col=DwellEvent.entered_at_utc,
            cutoff_utc=cutoff,
            dry_run=dry_run,
            batch_size=batch_size,
        )
        stats.shelf_observations_deleted = _batched_delete(
            db,
            ShelfObservation,
            store_id=store.id,
            time_col=ShelfObservation.observed_at_utc,
            cutoff_utc=cutoff,
            dry_run=dry_run,
            batch_size=batch_size,
        )

        stats.media_files_deleted = len(files_to_delete)
        if not dry_run:
            db.commit()
            for file_path in sorted(files_to_delete):
                file_path.unlink(missing_ok=True)

        report.stores.append(stats)

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense configurable retention purge job")
    parser.add_argument("--dry-run", action="store_true", help="Report deletions without removing rows or files")
    parser.add_argument(
        "--include-demo",
        action="store_true",
        help="Include synthetic is_demo=true stores in retention purge",
    )
    parser.add_argument("--batch-size", type=int, default=1000)
    args = parser.parse_args(argv)

    from backend.config import get_settings
    from backend.db.session import get_session_factory

    settings = get_settings()
    session_factory = get_session_factory()
    with session_factory() as db:
        report = run_retention_purge(
            db,
            Path(settings.media_root),
            dry_run=args.dry_run,
            include_demo=args.include_demo,
            batch_size=max(1, args.batch_size),
        )
    print(json.dumps(report.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
