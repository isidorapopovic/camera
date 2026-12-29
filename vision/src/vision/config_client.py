from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import httpx

from vision.models import NormalizedPoint, WorkerMetrics, ZoneConfig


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


class BackendConfigClient:
    """HTTP client fetching worker camera config & posting heartbeats using INGEST_API_KEY."""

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
        )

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

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
