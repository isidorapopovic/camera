import { useEffect, useState } from "react";
import type { LiveCameraStatusItem } from "../api/client";

interface SyntheticCameraFeedProps {
  camera: LiveCameraStatusItem;
  showHud: boolean;
  storeTimezone: string;
  compact?: boolean;
}

interface SimDot {
  id: string;
  x: number;
  y: number;
  dwellSec: number;
}

function shelfColor(state: string | null): { stroke: string; fill: string } {
  if (state === "empty") return { stroke: "#ef4444", fill: "rgba(239,68,68,0.22)" };
  if (state === "low") return { stroke: "#f59e0b", fill: "rgba(245,158,11,0.22)" };
  if (state === "full") return { stroke: "#22c55e", fill: "rgba(34,197,94,0.2)" };
  return { stroke: "#94a3b8", fill: "rgba(148,163,184,0.18)" };
}

function computeDots(t: number): SimDot[] {
  // Dot A1 walks inward across bottom entrance line and loops gently through center aisle
  const p1 = (t * 0.08) % 1;
  const a1y = 0.92 - p1 * 0.56;
  const a1x = 0.46 + Math.sin(p1 * Math.PI * 2) * 0.06;

  // Dot B4 lingers beside Premium Coffee shelf (left)
  const p2 = (t * 0.05) % 1;
  const b4x = 0.28 + Math.sin(p2 * Math.PI * 2) * 0.03;
  const b4y = 0.46 + Math.cos(p2 * Math.PI * 2) * 0.025;
  const b4Dwell = (t * 1.0) % 24;

  // Dot C7 pauses near Party Snacks shelf (right)
  const p3 = (t * 0.06 + 0.35) % 1;
  const c7x = 0.72 + Math.cos(p3 * Math.PI * 2) * 0.035;
  const c7y = 0.48 + Math.sin(p3 * Math.PI * 2) * 0.04;
  const c7Dwell = (t * 0.8 + 4) % 18;

  return [
    { id: "#A1", x: a1x, y: a1y, dwellSec: p1 > 0.35 ? (p1 - 0.35) * 14 : 0 },
    { id: "#B4", x: b4x, y: b4y, dwellSec: b4Dwell },
    { id: "#C7", x: c7x, y: c7y, dwellSec: c7Dwell },
  ];
}

export function SyntheticCameraFeed({
  camera,
  showHud,
  storeTimezone,
  compact = false,
}: SyntheticCameraFeedProps) {
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setTick((prev) => prev + 0.25);
    }, 250);
    return () => window.clearInterval(timer);
  }, []);

  const dots = computeDots(tick);
  const clockStr = new Intl.DateTimeFormat("en-GB", {
    timeZone: storeTimezone,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date());

  const hasZones = camera.zones.length > 0;

  return (
    <div
      className={`sim-feed-stage ${compact ? "is-compact" : ""}`}
      data-testid={`synthetic-feed-${camera.camera_id}`}
    >
      <svg viewBox="0 0 640 360" className="sim-feed-svg" role="img" aria-label={`${camera.camera_name} synthetic simulation`}>
        <defs>
          <pattern id={`grid-${camera.camera_id}`} width="40" height="40" patternUnits="userSpaceOnUse">
            <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(148,163,184,0.14)" strokeWidth="1" />
          </pattern>
        </defs>

        <rect width="640" height="360" fill="#101b24" />
        <rect width="640" height="360" fill={`url(#grid-${camera.camera_id})`} />

        {/* Subtle synthetic fixture blocks */}
        <rect x="46" y="48" width="204" height="82" rx="4" fill="#182836" stroke="#2d4354" strokeWidth="1.5" />
        <rect x="390" y="48" width="204" height="82" rx="4" fill="#182836" stroke="#2d4354" strokeWidth="1.5" />
        <rect x="275" y="132" width="90" height="128" rx="4" fill="#162430" stroke="#273a4a" strokeWidth="1" />

        {showHud && (
          <>
            {hasZones ? (
              camera.zones.map((z) => {
                if (z.zone_type === "entrance_line" && z.polygon_norm.length === 2) {
                  const [p1, p2] = z.polygon_norm;
                  const x1 = p1[0] * 640;
                  const y1 = p1[1] * 360;
                  const x2 = p2[0] * 640;
                  const y2 = p2[1] * 360;
                  const mx = (x1 + x2) / 2;
                  const my = (y1 + y2) / 2;
                  const [vx, vy] = z.inward_vector ?? [0, -1];
                  return (
                    <g key={z.id}>
                      <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="#14b8a6" strokeWidth="2.5" strokeDasharray="6 4" />
                      <line
                        x1={mx}
                        y1={my}
                        x2={mx + vx * 24}
                        y2={my + vy * 24}
                        stroke="#14b8a6"
                        strokeWidth="2.5"
                      />
                      <circle cx={mx + vx * 24} cy={my + vy * 24} r="3.5" fill="#14b8a6" />
                      <text x={mx} y={my + 16} textAnchor="middle" fill="#99f6e4" fontSize="11" fontWeight="600">
                        {z.name} (IN)
                      </text>
                    </g>
                  );
                }
                if (z.polygon_norm.length >= 3) {
                  const pts = z.polygon_norm.map(([x, y]) => `${x * 640},${y * 360}`).join(" ");
                  const minX = Math.min(...z.polygon_norm.map(([x]) => x * 640));
                  const minY = Math.min(...z.polygon_norm.map(([, y]) => y * 360));
                  const style =
                    z.zone_type === "shelf"
                      ? shelfColor(z.shelf_state)
                      : { stroke: "#60a5fa", fill: "rgba(96,165,250,0.12)" };
                  const lbl = z.zone_type === "shelf" ? `${z.name}: ${(z.shelf_state ?? "unknown").toUpperCase()}` : z.name;
                  return (
                    <g key={z.id}>
                      <polygon points={pts} fill={style.fill} stroke={style.stroke} strokeWidth="2" />
                      <text x={minX + 6} y={Math.max(36, minY + 15)} fill="#f1f5f9" fontSize="11" fontWeight="600">
                        {lbl}
                      </text>
                    </g>
                  );
                }
                return null;
              })
            ) : (
              <>
                <rect x="46" y="48" width="204" height="82" fill="rgba(34,197,94,0.16)" stroke="#22c55e" strokeWidth="2" />
                <text x="54" y="68" fill="#dcfce7" fontSize="11" fontWeight="600">
                  Premium Coffee: FULL
                </text>
                <rect x="390" y="48" width="204" height="82" fill="rgba(239,68,68,0.18)" stroke="#ef4444" strokeWidth="2" />
                <text x="398" y="68" fill="#fee2e2" fontSize="11" fontWeight="600">
                  Party Snacks: EMPTY
                </text>
                <line x1="110" y1="304" x2="530" y2="304" stroke="#14b8a6" strokeWidth="2.5" strokeDasharray="6 4" />
                <text x="320" y="322" textAnchor="middle" fill="#99f6e4" fontSize="11" fontWeight="600">
                  Main Entrance (IN)
                </text>
              </>
            )}
          </>
        )}

        {/* Anonymous floor-dot trajectories (no identity / no faces) */}
        {dots.map((d) => {
          const cx = d.x * 640;
          const cy = d.y * 360;
          return (
            <g key={d.id}>
              <circle cx={cx} cy={cy} r="13" fill="rgba(56,189,248,0.18)" />
              <circle cx={cx} cy={cy} r="6.5" fill="#38bdf8" stroke="#0f172a" strokeWidth="1.5" />
              {showHud && (
                <text x={cx + 10} y={cy + 4} fill="#e2e8f0" fontSize="10.5" fontFamily="monospace">
                  {d.id}
                  {d.dwellSec >= 1 ? ` ${d.dwellSec.toFixed(0)}s` : ""}
                </text>
              )}
            </g>
          );
        })}

        {/* Compact top telemetry bar */}
        <rect x="0" y="0" width="640" height="24" fill="rgba(10,18,26,0.9)" />
        <text x="12" y="16" fill="#fde68a" fontSize="10.5" fontFamily="monospace" fontWeight="600">
          SIMULATION | {dots.length} anonymous dots | {clockStr} {storeTimezone} | BLUR ON
        </text>
      </svg>
    </div>
  );
}
