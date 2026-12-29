import { type FormEvent, useEffect, useState } from "react";
import {
  api,
  ApiError,
  type CameraItem,
  type ProductItem,
  type ZoneItem,
} from "../api/client";
import { ProductLinkModal } from "../components/ProductLinkModal";
import { ZoneCanvasEditor } from "../components/ZoneCanvasEditor";

interface CamerasSetupPageProps {
  role: "owner" | "staff";
}

export function CamerasSetupPage({ role }: CamerasSetupPageProps) {
  const canEdit = role === "owner";
  const [cameras, setCameras] = useState<CameraItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [zones, setZones] = useState<ZoneItem[]>([]);
  const [products, setProducts] = useState<ProductItem[]>([]);
  const [snapshotUrl, setSnapshotUrl] = useState<string | null>(null);
  const [snapshotMeta, setSnapshotMeta] = useState<string | null>(null);
  const [linkingZone, setLinkingZone] = useState<ZoneItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [camName, setCamName] = useState("");
  const [sourceType, setSourceType] = useState<"file" | "rtsp">("file");
  const [sourceRef, setSourceRef] = useState("");
  const [credEnvKey, setCredEnvKey] = useState("");

  async function loadAll() {
    try {
      const [cams, prods] = await Promise.all([api.listCameras(), api.listProducts()]);
      setCameras(cams);
      setProducts(prods);
      const nextSelected = selectedId && cams.some((c) => c.id === selectedId) ? selectedId : cams[0]?.id ?? null;
      setSelectedId(nextSelected);
      if (nextSelected) {
        setZones(await api.listZones(nextSelected));
      } else {
        setZones([]);
      }
    } catch {
      setError("Failed to load cameras and setup data.");
    }
  }

  useEffect(() => {
    void loadAll();
  }, []);

  async function handleSelectCamera(id: string) {
    setSelectedId(id);
    setSnapshotUrl(null);
    setSnapshotMeta(null);
    setError(null);
    try {
      setZones(await api.listZones(id));
    } catch {
      setError("Could not load zones for this camera.");
    }
  }

  async function handleAddCamera(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const created = await api.createCamera({
        name: camName.trim(),
        source_type: sourceType,
        source_ref: sourceRef.trim(),
        credentials_env_key: credEnvKey.trim() || null,
      });
      setCamName("");
      setSourceRef("");
      setCredEnvKey("");
      setCameras((prev) => [...prev, created]);
      await handleSelectCamera(created.id);
    } catch (err) {
      if (err instanceof ApiError && err.detail) {
        setError(err.detail);
      } else {
        setError("Could not add camera. Never embed plaintext RTSP passwords in the URL.");
      }
    }
  }

  async function handleCaptureFrame() {
    if (!selectedId) return;
    setError(null);
    try {
      const snap = await api.captureSnapshot(selectedId);
      setSnapshotUrl(`${snap.snapshot_url}?t=${Date.now()}`);
      setSnapshotMeta(
        `${snap.width}x${snap.height} · ${snap.blurred_person_count} person(s) blurred${
          snap.is_synthetic_frame ? " · Synthetic demo frame" : ""
        }`,
      );
    } catch {
      setError("Could not capture frame from camera.");
    }
  }

  const selectedCamera = cameras.find((c) => c.id === selectedId) ?? null;

  return (
    <div className="setup-grid">
      <section className="setup-sidebar">
        <h2>Cameras</h2>
        {error && (
          <div className="alert-error" role="alert">
            {error}
          </div>
        )}

        <ul className="camera-list">
          {cameras.map((cam) => (
            <li key={cam.id}>
              <button
                type="button"
                className={cam.id === selectedId ? "camera-item active" : "camera-item"}
                onClick={() => void handleSelectCamera(cam.id)}
              >
                <strong>{cam.name}</strong>
                <span>
                  {cam.source_type} · {cam.status}
                </span>
              </button>
            </li>
          ))}
        </ul>

        {canEdit && (
          <form className="add-camera-form" onSubmit={(e) => void handleAddCamera(e)}>
            <h3>Add camera</h3>
            <input
              placeholder="Camera name"
              value={camName}
              onChange={(e) => setCamName(e.target.value)}
              required
            />
            <select
              aria-label="Source type"
              value={sourceType}
              onChange={(e) => setSourceType(e.target.value as "file" | "rtsp")}
            >
              <option value="file">Video file path</option>
              <option value="rtsp">RTSP URL (no password)</option>
            </select>
            <input
              placeholder={sourceType === "file" ? "local_clips/cam.mp4" : "rtsp://192.168.1.50/stream"}
              value={sourceRef}
              onChange={(e) => setSourceRef(e.target.value)}
              required
            />
            {sourceType === "rtsp" && (
              <input
                placeholder="Env var key (e.g. CAM_DOOR_CREDS)"
                value={credEnvKey}
                onChange={(e) => setCredEnvKey(e.target.value)}
              />
            )}
            <button type="submit" className="btn-primary">
              Add camera
            </button>
          </form>
        )}
      </section>

      <section className="setup-main">
        {selectedCamera ? (
          <>
            <div className="setup-header-row">
              <div>
                <h2>{selectedCamera.name}</h2>
                <p className="muted-copy tabular">
                  Source: {selectedCamera.source_ref} · Target {selectedCamera.target_person_fps} FPS ·
                  Shelf check every {selectedCamera.shelf_check_interval_sec}s
                </p>
              </div>
              {canEdit && (
                <button type="button" className="btn-primary-inline" onClick={() => void handleCaptureFrame()}>
                  Capture frame
                </button>
              )}
            </div>

            {snapshotMeta && <p className="snapshot-meta tabular">{snapshotMeta}</p>}

            <ZoneCanvasEditor
              imageUrl={snapshotUrl}
              zones={zones}
              canEdit={canEdit}
              onSaveZone={async (payload) => {
                const created = await api.createZone({
                  camera_id: selectedCamera.id,
                  ...payload,
                });
                setZones((prev) => [...prev, created]);
              }}
            />

            <div className="zone-list-card">
              <h3>Defined zones ({zones.length})</h3>
              {zones.length === 0 ? (
                <p className="muted-copy">No zones drawn for this camera yet.</p>
              ) : (
                <table className="ops-table">
                  <thead>
                    <tr>
                      <th>Name</th>
                      <th>Type</th>
                      <th>Linked products</th>
                      {canEdit && <th>Actions</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {zones.map((z) => (
                      <tr key={z.id}>
                        <td>{z.name}</td>
                        <td>
                          <span className={`zone-badge ${z.zone_type}`}>{z.zone_type}</span>
                        </td>
                        <td>
                          {z.products.length === 0
                            ? "Unlinked"
                            : z.products
                                .map((p) => `${p.sku}${p.is_primary ? " (primary)" : ""}`)
                                .join(", ")}
                        </td>
                        {canEdit && (
                          <td className="row-actions">
                            <button
                              type="button"
                              className="btn-secondary"
                              onClick={() => setLinkingZone(z)}
                            >
                              Link products
                            </button>
                            <button
                              type="button"
                              className="btn-danger-ghost"
                              onClick={() => {
                                void api.deleteZone(z.id).then(() => {
                                  setZones((prev) => prev.filter((item) => item.id !== z.id));
                                });
                              }}
                            >
                              Delete
                            </button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </>
        ) : (
          <div className="placeholder-panel">
            <h2>No cameras configured</h2>
            <p>Add a camera on the left to capture a blurred still frame and draw zones.</p>
          </div>
        )}
      </section>

      {linkingZone && (
        <ProductLinkModal
          zone={linkingZone}
          products={products}
          onClose={() => setLinkingZone(null)}
          onSaved={(updatedZone, updatedProds) => {
            setZones((prev) => prev.map((z) => (z.id === updatedZone.id ? updatedZone : z)));
            setProducts(updatedProds);
            setLinkingZone(null);
          }}
        />
      )}
    </div>
  );
}
