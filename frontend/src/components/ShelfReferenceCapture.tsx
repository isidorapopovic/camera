import { type ChangeEvent, useEffect, useState } from "react";
import { api, type ShelfReferenceItem } from "../api/client";

interface ShelfReferenceCaptureProps {
  zoneId: string;
  zoneName: string;
  onClose: () => void;
  onUpdated: () => Promise<void>;
}

export function ShelfReferenceCapture({
  zoneId,
  zoneName,
  onClose,
  onUpdated,
}: ShelfReferenceCaptureProps) {
  const [refs, setRefs] = useState<ShelfReferenceItem[]>([]);
  const [busy, setBusy] = useState<"full" | "empty" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function loadRefs() {
    try {
      setRefs(await api.listShelfReferences(zoneId));
    } catch {
      setError("Could not load existing shelf references.");
    }
  }

  useEffect(() => {
    void loadRefs();
  }, [zoneId]);

  async function handleCapture(type: "full" | "empty", file?: File) {
    setBusy(type);
    setError(null);
    try {
      await api.uploadShelfReference(zoneId, type, file);
      await loadRefs();
      await onUpdated();
    } catch {
      setError(`Could not save ${type} reference image.`);
    } finally {
      setBusy(null);
    }
  }

  function handleFileChange(type: "full" | "empty", event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (file) {
      void handleCapture(type, file);
    }
    event.target.value = "";
  }

  const fullRef = refs.find((r) => r.reference_type === "full");
  const emptyRef = refs.find((r) => r.reference_type === "empty");

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={`References for ${zoneName}`}>
      <div className="modal-card modal-wide">
        <div className="modal-header">
          <div>
            <h3>Shelf references: {zoneName}</h3>
            <p className="muted-copy">
              People are automatically blurred before saving any reference image to disk.
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>

        {error && <div className="form-error">{error}</div>}

        <div className="ref-grid">
          <div className="ref-slot">
            <h4>Full shelf reference</h4>
            {fullRef ? (
              <img src={fullRef.image_url} alt={`${zoneName} full reference`} className="ref-preview" />
            ) : (
              <div className="ref-empty">No full reference saved yet</div>
            )}
            <div className="ref-actions">
              <button
                type="button"
                className="btn-primary-inline"
                disabled={busy !== null}
                onClick={() => void handleCapture("full")}
              >
                {busy === "full" ? "Saving..." : "Capture full"}
              </button>
              <label className="btn-secondary file-label">
                Upload image
                <input
                  type="file"
                  accept="image/png,image/jpeg"
                  hidden
                  onChange={(e) => handleFileChange("full", e)}
                />
              </label>
            </div>
          </div>

          <div className="ref-slot">
            <h4>Empty shelf reference</h4>
            {emptyRef ? (
              <img src={emptyRef.image_url} alt={`${zoneName} empty reference`} className="ref-preview" />
            ) : (
              <div className="ref-empty">No empty reference saved yet</div>
            )}
            <div className="ref-actions">
              <button
                type="button"
                className="btn-primary-inline"
                disabled={busy !== null}
                onClick={() => void handleCapture("empty")}
              >
                {busy === "empty" ? "Saving..." : "Capture empty"}
              </button>
              <label className="btn-secondary file-label">
                Upload image
                <input
                  type="file"
                  accept="image/png,image/jpeg"
                  hidden
                  onChange={(e) => handleFileChange("empty", e)}
                />
              </label>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
