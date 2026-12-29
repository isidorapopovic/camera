import { type MouseEvent, useState } from "react";
import type { ZoneItem, ZoneType } from "../api/client";
import {
  clientToNorm,
  computeUnitNormal,
  type NormPoint,
  validateDraftZone,
} from "./zoneGeometry";

const ZONE_COLORS: Record<ZoneType, { stroke: string; fill: string }> = {
  entrance_line: { stroke: "#0E6B5E", fill: "rgba(14, 107, 94, 0.2)" },
  aisle: { stroke: "#1D4ED8", fill: "rgba(29, 78, 216, 0.16)" },
  shelf: { stroke: "#B45309", fill: "rgba(180, 83, 9, 0.18)" },
};

interface ZoneCanvasEditorProps {
  imageUrl: string | null;
  zones: ZoneItem[];
  canEdit: boolean;
  onSaveZone: (payload: {
    name: string;
    zone_type: ZoneType;
    polygon_norm: NormPoint[];
    inward_vector: NormPoint | null;
  }) => Promise<void>;
}

export function ZoneCanvasEditor({ imageUrl, zones, canEdit, onSaveZone }: ZoneCanvasEditorProps) {
  const [zoneType, setZoneType] = useState<ZoneType>("entrance_line");
  const [zoneName, setZoneName] = useState("");
  const [draftPts, setDraftPts] = useState<NormPoint[]>([]);
  const [flipNormal, setFlipNormal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  function handleCanvasClick(event: MouseEvent<SVGSVGElement>) {
    if (!canEdit) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const pt = clientToNorm(event.clientX, event.clientY, rect);
    setError(null);
    if (zoneType === "entrance_line" && draftPts.length >= 2) {
      setDraftPts([pt]);
      return;
    }
    setDraftPts((prev) => [...prev, pt]);
  }

  async function handleSave() {
    const trimmed = zoneName.trim();
    if (!trimmed) {
      setError("Enter a zone name before saving.");
      return;
    }
    const validationErr = validateDraftZone(zoneType, draftPts);
    if (validationErr) {
      setError(validationErr);
      return;
    }
    const inward =
      zoneType === "entrance_line" ? computeUnitNormal(draftPts[0], draftPts[1], flipNormal) : null;
    setSaving(true);
    setError(null);
    try {
      await onSaveZone({
        name: trimmed,
        zone_type: zoneType,
        polygon_norm: draftPts,
        inward_vector: inward,
      });
      setZoneName("");
      setDraftPts([]);
      setFlipNormal(false);
    } catch {
      setError("Could not save zone. Check permissions and coordinates.");
    } finally {
      setSaving(false);
    }
  }

  const draftNormal =
    zoneType === "entrance_line" && draftPts.length === 2
      ? computeUnitNormal(draftPts[0], draftPts[1], flipNormal)
      : null;

  return (
    <div className="zone-editor-card">
      {canEdit && (
        <div className="zone-toolbar">
          <select
            aria-label="Zone type"
            value={zoneType}
            onChange={(e) => {
              setZoneType(e.target.value as ZoneType);
              setDraftPts([]);
              setError(null);
            }}
          >
            <option value="entrance_line">Entrance line (2 pts)</option>
            <option value="aisle">Aisle zone (3+ pts)</option>
            <option value="shelf">Shelf region (3+ pts)</option>
          </select>

          <input
            type="text"
            placeholder="Zone name (e.g. Main Entrance)"
            aria-label="Zone name"
            value={zoneName}
            onChange={(e) => setZoneName(e.target.value)}
          />

          {zoneType === "entrance_line" && (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setFlipNormal((prev) => !prev)}
            >
              Flip inward arrow
            </button>
          )}

          <button
            type="button"
            className="btn-secondary"
            disabled={draftPts.length === 0}
            onClick={() => setDraftPts([])}
          >
            Clear draft
          </button>

          <button
            type="button"
            className="btn-primary-inline"
            disabled={saving}
            onClick={() => void handleSave()}
          >
            {saving ? "Saving..." : "Save zone"}
          </button>
        </div>
      )}

      {error && (
        <div className="alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="canvas-stage">
        {imageUrl ? (
          <img src={imageUrl} alt="Person-blurred camera still frame" className="canvas-bg" />
        ) : (
          <div className="canvas-empty">
            Capture or upload a person-blurred frame to draw normalized zones.
          </div>
        )}

        <svg
          className="canvas-overlay"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="none"
          role="img"
          aria-label="Normalized zone drawing surface"
          onClick={handleCanvasClick}
          style={{ cursor: canEdit ? "crosshair" : "default" }}
        >
          <defs>
            <marker
              id="inward-arrow"
              markerWidth="10"
              markerHeight="10"
              refX="8"
              refY="3"
              orient="auto"
            >
              <path d="M0,0 L0,6 L9,3 z" fill="#0E6B5E" />
            </marker>
          </defs>

          {zones.map((z) => {
            const colors = ZONE_COLORS[z.zone_type];
            if (z.zone_type === "entrance_line" && z.polygon_norm.length === 2) {
              const [a, b] = z.polygon_norm;
              const mx = ((a[0] + b[0]) / 2) * 1000;
              const my = ((a[1] + b[1]) / 2) * 1000;
              const vec = z.inward_vector ?? [0, 1];
              return (
                <g key={z.id}>
                  <line
                    x1={a[0] * 1000}
                    y1={a[1] * 1000}
                    x2={b[0] * 1000}
                    y2={b[1] * 1000}
                    stroke={colors.stroke}
                    strokeWidth={6}
                  />
                  <line
                    x1={mx}
                    y1={my}
                    x2={mx + vec[0] * 90}
                    y2={my + vec[1] * 90}
                    stroke={colors.stroke}
                    strokeWidth={5}
                    markerEnd="url(#inward-arrow)"
                  />
                  <text x={mx + 12} y={my - 12} fill={colors.stroke} fontSize={26} fontWeight={600}>
                    {z.name}
                  </text>
                </g>
              );
            }
            const ptsStr = z.polygon_norm.map(([x, y]) => `${x * 1000},${y * 1000}`).join(" ");
            const labelX = (z.polygon_norm[0]?.[0] ?? 0) * 1000 + 8;
            const labelY = (z.polygon_norm[0]?.[1] ?? 0) * 1000 + 28;
            return (
              <g key={z.id}>
                <polygon points={ptsStr} fill={colors.fill} stroke={colors.stroke} strokeWidth={4} />
                <text x={labelX} y={labelY} fill={colors.stroke} fontSize={24} fontWeight={600}>
                  {z.name}
                </text>
              </g>
            );
          })}

          {draftPts.length > 0 && (
            <g>
              {zoneType === "entrance_line" && draftPts.length === 2 ? (
                <>
                  <line
                    x1={draftPts[0][0] * 1000}
                    y1={draftPts[0][1] * 1000}
                    x2={draftPts[1][0] * 1000}
                    y2={draftPts[1][1] * 1000}
                    stroke="#0E6B5E"
                    strokeDasharray="12,8"
                    strokeWidth={6}
                  />
                  {draftNormal && (
                    <line
                      x1={((draftPts[0][0] + draftPts[1][0]) / 2) * 1000}
                      y1={((draftPts[0][1] + draftPts[1][1]) / 2) * 1000}
                      x2={((draftPts[0][0] + draftPts[1][0]) / 2) * 1000 + draftNormal[0] * 110}
                      y2={((draftPts[0][1] + draftPts[1][1]) / 2) * 1000 + draftNormal[1] * 110}
                      stroke="#0E6B5E"
                      strokeWidth={6}
                      markerEnd="url(#inward-arrow)"
                    />
                  )}
                </>
              ) : (
                <polyline
                  points={draftPts.map(([x, y]) => `${x * 1000},${y * 1000}`).join(" ")}
                  fill="rgba(14,107,94,0.12)"
                  stroke="#0E6B5E"
                  strokeDasharray="10,6"
                  strokeWidth={4}
                />
              )}
              {draftPts.map(([x, y], idx) => (
                <circle key={idx} cx={x * 1000} cy={y * 1000} r={10} fill="#0E6B5E" />
              ))}
            </g>
          )}
        </svg>
      </div>
      <div className="canvas-legend">
        <span>Click the frame to place vertices ({draftPts.length} draft point{draftPts.length === 1 ? "" : "s"}).</span>
        <span>All coordinates save normalized in [0.0, 1.0].</span>
      </div>
    </div>
  );
}
