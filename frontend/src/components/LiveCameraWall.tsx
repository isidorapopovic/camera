import { useCallback, useEffect, useState } from "react";
import { api, type LiveCameraStatusItem } from "../api/client";
import { SyntheticCameraFeed } from "./SyntheticCameraFeed";

interface LiveCameraWallProps {
  storeTimezone: string;
}

function renderStatusBadge(cam: LiveCameraStatusItem) {
  if (cam.is_live) {
    return (
      <span className="cam-badge badge-live">
        <span className="cam-live-dot" aria-hidden="true" />
        LIVE
      </span>
    );
  }
  if (cam.is_demo) {
    return <span className="cam-badge badge-sim">SYNTHETIC DEMO SIMULATION</span>;
  }
  if (cam.last_snapshot_url) {
    return <span className="cam-badge badge-static">STATIC SNAPSHOT — WORKER OFFLINE</span>;
  }
  return <span className="cam-badge badge-offline">OFFLINE / NO LIVE STREAM (UNKNOWN)</span>;
}

function renderStage(
  cam: LiveCameraStatusItem,
  showHud: boolean,
  storeTimezone: string,
  compact: boolean,
  onStreamError?: () => void,
) {
  if (cam.is_live) {
    return (
      <img
        src={api.cameraLiveMjpegUrl(cam.camera_id, showHud)}
        alt={`${cam.camera_name} live feed`}
        className={`cam-stage-media ${compact ? "is-compact" : ""}`}
        onError={onStreamError}
      />
    );
  }
  if (cam.is_demo) {
    return <SyntheticCameraFeed camera={cam} showHud={showHud} storeTimezone={storeTimezone} compact={compact} />;
  }
  if (cam.last_snapshot_url) {
    return (
      <img
        src={cam.last_snapshot_url}
        alt={`${cam.camera_name} static blurred snapshot`}
        className={`cam-stage-media is-stale ${compact ? "is-compact" : ""}`}
      />
    );
  }
  return (
    <div className="cam-offline-placeholder">
      <strong>No live frames received</strong>
      <span>Waiting for vision worker stream (15s TTL expired or offline).</span>
    </div>
  );
}

export function LiveCameraWall({ storeTimezone }: LiveCameraWallProps) {
  const [cameras, setCameras] = useState<LiveCameraStatusItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [showHud, setShowHud] = useState(true);
  const [inspectedId, setInspectedId] = useState<string | null>(null);
  const [failedStreams, setFailedStreams] = useState<Record<string, boolean>>({});

  const refresh = useCallback(async () => {
    try {
      const rows = await api.listCamerasLiveStatus();
      const list = Array.isArray(rows) ? rows : [];
      setCameras(list);
      setFailedStreams((prev) => {
        const next = { ...prev };
        for (const r of list) {
          if (r.is_live && next[r.camera_id]) {
            delete next[r.camera_id];
          }
        }
        return next;
      });
    } catch {
      // Keep previous state cleanly on transient poll errors.
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, 4000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const inspected = cameras.find((c) => c.camera_id === inspectedId) ?? null;

  return (
    <section className="panel-card live-wall-panel" aria-label="Live camera feeds">
      <div className="panel-header-row">
        <div>
          <h3>Live camera feeds</h3>
          <p className="muted-copy">
            RAM-only blurred previews (zero raw video saved to disk; 15s TTL).
          </p>
        </div>
        <div className="live-wall-controls">
          <span className="blur-lock-pill" title="Person blurring cannot be disabled">
            Person blur: LOCKED ON
          </span>
          <button
            type="button"
            className={`filter-btn ${showHud ? "active" : ""}`}
            onClick={() => setShowHud((prev) => !prev)}
            aria-pressed={showHud}
          >
            HUD overlays: {showHud ? "ON" : "OFF"}
          </button>
        </div>
      </div>

      {loading ? (
        <p className="muted-copy">Checking camera feeds...</p>
      ) : cameras.length === 0 ? (
        <p className="muted-copy">No cameras configured yet. Add one in Cameras and setup.</p>
      ) : (
        <div className={`live-wall-grid ${cameras.length === 1 ? "is-single" : ""}`}>
          {cameras.map((cam) => {
            const effectiveCam: LiveCameraStatusItem = failedStreams[cam.camera_id]
              ? { ...cam, is_live: false }
              : cam;
            return (
              <article className="live-cam-card" key={cam.camera_id}>
                <div className="live-cam-stage">
                  {renderStage(effectiveCam, showHud, storeTimezone, true, () =>
                    setFailedStreams((prev) => ({ ...prev, [cam.camera_id]: true })),
                  )}
                  <div className="live-cam-badge-bar">{renderStatusBadge(effectiveCam)}</div>
                  <button
                    type="button"
                    className="live-cam-inspect-btn"
                    aria-label={`Inspect ${cam.camera_name}`}
                    onClick={() => setInspectedId(cam.camera_id)}
                  >
                    Expand
                  </button>
                </div>
                <div className="live-cam-footer tabular">
                  <div>
                    <strong>{cam.camera_name}</strong>
                    <span className="live-cam-sub">
                      {cam.zones.length} zone{cam.zones.length === 1 ? "" : "s"}
                      {effectiveCam.is_live && cam.preview_fps !== null
                        ? ` · ${cam.preview_fps.toFixed(1)} FPS · ${cam.active_tracks} active`
                        : effectiveCam.is_demo
                          ? " · Simulated floor dots"
                          : " · Unknown live state"}
                    </span>
                  </div>
                  <span className="muted-copy">{storeTimezone}</span>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {inspected && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Live camera inspector">
          <div className="modal-card modal-inspector">
            <div className="modal-header">
              <div>
                <h3>{inspected.camera_name}</h3>
                <div className="inspector-meta-row">
                  {renderStatusBadge(inspected)}
                  <span className="blur-lock-pill">Person blur: LOCKED ON</span>
                  <button
                    type="button"
                    className={`filter-btn ${showHud ? "active" : ""}`}
                    onClick={() => setShowHud((prev) => !prev)}
                  >
                    HUD overlays: {showHud ? "ON" : "OFF"}
                  </button>
                </div>
              </div>
              <button type="button" className="btn-secondary" onClick={() => setInspectedId(null)}>
                Close
              </button>
            </div>

            <div className="inspector-stage">
              {renderStage(inspected, showHud, storeTimezone, false)}
            </div>

            {inspected.zones.length > 0 && (
              <div className="inspector-zones">
                <h4>Configured zones &amp; shelf status</h4>
                <div className="inspector-zone-chips">
                  {inspected.zones.map((z) => (
                    <span key={z.id} className={`inspector-chip type-${z.zone_type}`}>
                      <strong>{z.name}</strong>
                      <span>
                        {z.zone_type === "shelf"
                          ? (z.shelf_state ?? "unknown").toUpperCase()
                          : z.zone_type.replace("_", " ")}
                      </span>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
