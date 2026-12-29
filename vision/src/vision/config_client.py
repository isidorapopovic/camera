from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from uuid import UUID

import cv2
import httpx
import numpy as np

from vision.models import NormalizedPoint, ShelfReferenceBundle, WorkerMetrics, ZoneConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ShelfReferenceMeta:
    zone_id: UUID
    reference_id: UUID
    reference_type: str
    checksum_sha256: str
    download_url: str


@dataclass(frozen=True, slots=True)
class WorkerCameraConfig:
    camera_id: UUID
    store_id: UUID
    name: str
    source_type: str
    source_ref: str
    credentials_env_key: str | None
    target_person_fps: float
    shelf_check_interval_sec: int
    dwell_stop_sec: float
    dwell_engaged_sec: float
    save_blurred_alert_snapshots: bool
    zones: tuple[ZoneConfig, ...]
    shelf_references: tuple[ShelfReferenceMeta, ...] = ()
    store_timezone: str = "UTC"


class BackendConfigClient:
    """HTTP client fetching worker camera config, shelf refs & posting heartbeats using INGEST_API_KEY."""

    def __init__(
        self,
        api_url: str,
        ingest_api_key: str,
        client: httpx.Client | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {ingest_api_key}"}
        self._client = client or httpx.Client(timeout=timeout_sec)
        self._owns_client = client is None

    def fetch_camera_config(self, camera_id: UUID) -> WorkerCameraConfig:
        resp = self._client.get(
            f"{self._api_url}/api/v1/cameras/{camera_id}/config",
            headers=self._headers,
        )
        resp.raise_for_status()
        data = resp.json()
        cam = data["camera"]
        thr = data.get("store_thresholds", {})
        zones: list[ZoneConfig] = []
        for z in data.get("zones", []):
            iv = z.get("inward_vector")
            zones.append(
                ZoneConfig(
                    zone_id=UUID(z["zone_id"]),
                    camera_id=UUID(z["camera_id"]),
                    name=z["name"],
                    zone_type=z["zone_type"],
                    polygon_norm=tuple(NormalizedPoint(float(x), float(y)) for x, y in z["polygon_norm"]),
                    inward_vector=(float(iv[0]), float(iv[1])) if iv is not None else None,
                )
            )
        refs = tuple(
            ShelfReferenceMeta(
                zone_id=UUID(r["zone_id"]),
                reference_id=UUID(r["reference_id"]),
                reference_type=str(r["reference_type"]),
                checksum_sha256=str(r["checksum_sha256"]),
                download_url=str(r["download_url"]),
            )
            for r in data.get("shelf_references", [])
        )
        return WorkerCameraConfig(
            camera_id=UUID(cam["id"]),
            store_id=UUID(cam["store_id"]),
            name=cam["name"],
            source_type=cam["source_type"],
            source_ref=cam["source_ref"],
            credentials_env_key=cam.get("credentials_env_key"),
            target_person_fps=float(cam.get("target_person_fps", 6.0)),
            shelf_check_interval_sec=int(cam.get("shelf_check_interval_sec", 45)),
            dwell_stop_sec=float(thr.get("dwell_stop_sec", 3.0)),
            dwell_engaged_sec=float(thr.get("dwell_engaged_sec", 15.0)),
            save_blurred_alert_snapshots=bool(thr.get("save_blurred_alert_snapshots", True)),
            zones=tuple(zones),
            shelf_references=refs,
            store_timezone=str(thr.get("store_timezone", "UTC")),
        )

    def fetch_shelf_references(self, config: WorkerCameraConfig) -> dict[UUID, ShelfReferenceBundle]:
        """Download and SHA-256-verify active full/empty reference PNGs per shelf zone."""
        per_zone: dict[UUID, dict[str, object]] = {}
        for meta in config.shelf_references:
            url = (
                meta.download_url
                if meta.download_url.startswith("http")
                else f"{self._api_url}{meta.download_url}"
            )
            try:
                resp = self._client.get(url, headers=self._headers)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                logger.warning("Failed to download shelf reference %s: %s", meta.reference_id, exc)
                continue
            digest = hashlib.sha256(resp.content).hexdigest()
            if digest != meta.checksum_sha256:
                logger.warning("SHA-256 mismatch for shelf reference %s; skipping", meta.reference_id)
                continue
            img = cv2.imdecode(np.frombuffer(resp.content, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                logger.warning("Could not decode PNG for shelf reference %s", meta.reference_id)
                continue
            entry = per_zone.setdefault(meta.zone_id, {})
            if meta.reference_type == "full":
                entry["full_image_bgr"] = img
                entry["full_checksum_sha256"] = digest
            elif meta.reference_type == "empty":
                entry["empty_image_bgr"] = img
                entry["empty_checksum_sha256"] = digest

        bundles: dict[UUID, ShelfReferenceBundle] = {}
        for z in config.zones:
            if z.zone_type != "shelf":
                continue
            entry = per_zone.get(z.zone_id, {})
            bundles[z.zone_id] = ShelfReferenceBundle(
                zone_id=z.zone_id,
                full_image_bgr=entry.get("full_image_bgr"),  # type: ignore[arg-type]
                empty_image_bgr=entry.get("empty_image_bgr"),  # type: ignore[arg-type]
                full_checksum_sha256=entry.get("full_checksum_sha256"),  # type: ignore[arg-type]
                empty_checksum_sha256=entry.get("empty_checksum_sha256"),  # type: ignore[arg-type]
            )
        return bundles

    def send_heartbeat(self, metrics: WorkerMetrics, status: str = "online") -> dict:
        resp = self._client.post(
            f"{self._api_url}/api/v1/ingest/heartbeat",
            headers=self._headers,
            json={
                "camera_id": str(metrics.camera_id),
                "status": status,
                "processing_fps": round(metrics.processing_fps, 2),
                "inference_ms_p50": round(metrics.inference_ms_p50, 2),
                "inference_ms_p95": round(metrics.inference_ms_p95, 2),
                "end_to_end_delay_ms": round(metrics.end_to_end_delay_ms, 2),
                "dropped_frames": metrics.dropped_frames,
                "cpu_pct": round(metrics.cpu_pct, 2),
                "memory_rss_mb": round(metrics.memory_rss_mb, 2),
                "buffer_pending_count": metrics.buffer_pending_count,
                "execution_provider": metrics.execution_provider,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def push_preview_frame(
        self,
        camera_id: UUID,
        hud_jpeg: bytes,
        clean_jpeg: bytes,
        *,
        fps: float,
        active_tracks: int,
        status: str = "online",
    ) -> dict:
        resp = self._client.post(
            f"{self._api_url}/api/v1/ingest/cameras/{camera_id}/preview-frame",
            headers=self._headers,
            files={
                "frame": ("preview_hud.jpg", hud_jpeg, "image/jpeg"),
                "clean_frame": ("preview_clean.jpg", clean_jpeg, "image/jpeg"),
            },
            data={
                "fps": f"{fps:.2f}",
                "active_tracks": str(active_tracks),
                "status": status,
            },
        )
        resp.raise_for_status()
        return resp.json()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
