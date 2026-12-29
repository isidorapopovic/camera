import { useCallback, useEffect, useState } from "react";
import { api, type HeatmapData, type ZoneSummaryRow } from "../api/client";
import { CsvExportButton } from "../components/CsvExportButton";
import { DateRangeFilter } from "../components/DateRangeFilter";
import { StoreTimezoneBadge } from "../components/StoreTimezoneBadge";

function defaultDates(days = 30): [string, string] {
  const end = new Date();
  const start = new Date(end.getTime() - (days - 1) * 86400000);
  return [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)];
}

function heatFill(intensity: number, isUnknown: boolean): string {
  if (isUnknown) return "rgba(100, 116, 139, 0.35)";
  const alpha = (0.18 + intensity * 0.58).toFixed(2);
  if (intensity >= 0.7) return `rgba(185, 28, 28, ${alpha})`;
  if (intensity >= 0.35) return `rgba(217, 119, 6, ${alpha})`;
  return `rgba(14, 107, 94, ${alpha})`;
}

interface ZonesHeatmapPageProps {
  storeTimezone: string;
}

export function ZonesHeatmapPage({ storeTimezone }: ZonesHeatmapPageProps) {
  const [initFrom, initTo] = defaultDates(30);
  const [fromDate, setFromDate] = useState(initFrom);
  const [toDate, setToDate] = useState(initTo);
  const [heatmap, setHeatmap] = useState<HeatmapData | null>(null);
  const [rows, setRows] = useState<ZoneSummaryRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [hm, zr] = await Promise.all([
        api.analyticsHeatmap(fromDate, toDate),
        api.analyticsZones(fromDate, toDate),
      ]);
      setHeatmap(hm);
      setRows(zr);
      setError(null);
    } catch {
      setError("Could not load zone dwell analytics.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, toDate]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="dash-page">
      <div className="section-header-row">
        <div>
          <h2>Zones and heatmap</h2>
          <p className="muted-copy">
            Stop counts (3s+), engaged dwell (15s+), and spatial intensity over normalized camera polygons.
          </p>
        </div>
        <div className="toolbar-inline">
          <StoreTimezoneBadge timezone={heatmap?.store_timezone ?? storeTimezone} />
          <CsvExportButton dataset="zones" fromDate={fromDate} toDate={toDate} />
        </div>
      </div>

      <div className="controls-bar">
        <DateRangeFilter
          fromDate={fromDate}
          toDate={toDate}
          onChange={(f, t) => {
            setFromDate(f);
            setToDate(t);
          }}
        />
      </div>

      {error && <div className="form-error">{error}</div>}

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Zone heatmap overlay</h3>
          <span className="muted-copy">Peak stops: {heatmap?.max_stops ?? 0}</span>
        </div>

        {loading ? (
          <p className="muted-copy">Loading heatmap...</p>
        ) : !heatmap || heatmap.cameras.length === 0 ? (
          <p className="muted-copy">No cameras or zones configured yet.</p>
        ) : (
          <div className="heatmap-grid">
            {heatmap.cameras.map((cam) => (
              <div className="heatmap-card" key={cam.camera_id}>
                <div className="panel-header-row">
                  <strong>{cam.camera_name}</strong>
                  <span className="pill">{cam.status}</span>
                </div>
                <div className="heatmap-stage">
                  {cam.snapshot_url && (
                    <img src={cam.snapshot_url} alt={`${cam.camera_name} blurred frame`} className="heatmap-bg" />
                  )}
                  <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="heatmap-svg">
                    {cam.zones.map((z) => {
                      const pts = z.polygon_norm.map(([x, y]) => `${x * 100},${y * 100}`).join(" ");
                      const [cx, cy] = z.centroid_norm;
                      return (
                        <g key={z.zone_id}>
                          <polygon
                            points={pts}
                            fill={heatFill(z.intensity, z.is_unknown)}
                            stroke={z.is_unknown ? "#64748b" : "#0f172a"}
                            strokeWidth="0.6"
                          />
                          <text
                            x={cx * 100}
                            y={cy * 100}
                            textAnchor="middle"
                            fontSize="3.6"
                            fontWeight="600"
                            fill="#0f172a"
                          >
                            {z.is_unknown ? `${z.zone_name}: ?` : `${z.zone_name} (${z.stops_count})`}
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Zone dwell metrics</h3>
        </div>
        {rows.length === 0 ? (
          <p className="muted-copy">No aisle or shelf zones configured.</p>
        ) : (
          <div className="table-scroll">
            <table className="data-table tabular">
              <thead>
                <tr>
                  <th>Zone</th>
                  <th>Type</th>
                  <th>Camera</th>
                  <th>Stops (3s+)</th>
                  <th>Engaged (15s+)</th>
                  <th>Avg dwell (s)</th>
                  <th>Unknown min</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.zone_id}>
                    <td><strong>{r.zone_name}</strong></td>
                    <td>{r.zone_type}</td>
                    <td>{r.camera_name}</td>
                    <td>{r.is_unknown ? "—" : r.stops_count}</td>
                    <td>{r.is_unknown ? "—" : r.engaged_count}</td>
                    <td>{r.avg_dwell_sec === null ? "—" : r.avg_dwell_sec.toFixed(1)}</td>
                    <td>{r.unknown_minutes}</td>
                    <td>
                      <span className={`state-badge ${r.is_unknown ? "badge-unknown" : "badge-full"}`}>
                        {r.is_unknown ? "Unknown" : "Valid"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
