import { useCallback, useEffect, useState } from "react";
import { api, type AlertItem, type ShelfStatusItem } from "../api/client";
import { ShelfReferenceCapture } from "../components/ShelfReferenceCapture";
import { useAlertStream } from "../hooks/useAlertStream";

const UNKNOWN_REASON_LABELS: Record<string, string> = {
  occluded_by_person: "Person blocking shelf view",
  camera_offline: "Camera offline",
  camera_moved: "Camera moved or misaligned",
  poor_image: "Poor image quality (dark or blurred)",
  missing_reference: "Full/empty reference missing",
};

const STATE_LABELS: Record<ShelfStatusItem["state"], string> = {
  full: "Full",
  low: "Low",
  empty: "Empty",
  unknown: "Unknown",
};

const ALERT_TYPE_LABELS: Record<string, string> = {
  shelf_empty: "Shelf empty",
  shelf_low: "Shelf low",
  camera_offline: "Camera offline",
  camera_degraded: "Camera degraded",
};

function formatLocalTime(isoUtc: string | null, timeZone: string): string {
  if (!isoUtc) return "Never";
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone,
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(isoUtc));
  } catch {
    return isoUtc;
  }
}

interface ShelvesAlertsPageProps {
  role: "owner" | "staff";
  storeTimezone: string;
}

export function ShelvesAlertsPage({ role, storeTimezone }: ShelvesAlertsPageProps) {
  const [shelves, setShelves] = useState<ShelfStatusItem[]>([]);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [filter, setFilter] = useState<"open" | "all" | "resolved">("open");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyAlertId, setBusyAlertId] = useState<string | null>(null);
  const [refZone, setRefZone] = useState<{ id: string; name: string } | null>(null);
  const [cropUrl, setCropUrl] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [shelfRows, alertRows] = await Promise.all([
        api.listShelvesStatus(),
        api.listAlerts(filter === "all" ? undefined : filter),
      ]);
      setShelves(shelfRows);
      setAlerts(alertRows);
      setError(null);
    } catch {
      setError("Could not load shelf status or alerts.");
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleStreamEvent = useCallback(
    (incoming: AlertItem) => {
      setAlerts((prev) => {
        const exists = prev.some((a) => a.id === incoming.id);
        const next = exists
          ? prev.map((a) => (a.id === incoming.id ? incoming : a))
          : [incoming, ...prev];
        if (filter === "open") {
          return next.filter((a) => a.status === "open" || a.status === "acknowledged");
        }
        if (filter === "resolved") {
          return next.filter((a) => a.status !== "open" && a.status !== "acknowledged");
        }
        return next;
      });
      void api
        .listShelvesStatus()
        .then(setShelves)
        .catch(() => undefined);
    },
    [filter],
  );

  const streamState = useAlertStream(handleStreamEvent);

  async function handleAction(alertId: string, action: "acknowledge" | "resolve" | "false_alarm") {
    setBusyAlertId(alertId);
    setError(null);
    try {
      const updated = await api.patchAlert(alertId, action);
      handleStreamEvent(updated);
    } catch {
      setError("Could not update alert status.");
    } finally {
      setBusyAlertId(null);
    }
  }

  const openCount = alerts.filter((a) => a.status === "open" || a.status === "acknowledged").length;

  return (
    <div className="shelves-page">
      <div className="section-header-row">
        <div>
          <h2>Shelves and alerts</h2>
          <p className="muted-copy">
            Shelf v1 compares unoccluded frames against blurred full/empty references. Unknown states never count as empty.
          </p>
        </div>
        <div className="stream-status-group">
          <span className={`live-pill ${streamState === "live" ? "is-live" : "is-reconnecting"}`}>
            <span className="live-dot" aria-hidden="true" />
            {streamState === "live" ? "Live" : "Reconnecting"}
          </span>
          <span className="pill tabular">{openCount} active</span>
        </div>
      </div>

      {error && <div className="form-error">{error}</div>}

      <section className="panel-card" aria-label="Shelf status">
        <div className="panel-header-row">
          <h3>Shelf status</h3>
          <span className="muted-copy tabular">{shelves.length} monitored</span>
        </div>

        {loading ? (
          <p className="muted-copy">Loading shelves...</p>
        ) : shelves.length === 0 ? (
          <p className="muted-copy">No shelf zones configured yet. Add a shelf region in Cameras and setup.</p>
        ) : (
          <div className="shelf-grid">
            {shelves.map((shelf) => (
              <div className={`shelf-card state-${shelf.state}`} key={shelf.zone_id}>
                <div className="shelf-card-top">
                  <div>
                    <div className="shelf-name">{shelf.zone_name}</div>
                    <div className="shelf-cam">{shelf.camera_name}</div>
                  </div>
                  <span className={`state-badge badge-${shelf.state}`}>
                    {STATE_LABELS[shelf.state]}
                  </span>
                </div>

                {shelf.state === "unknown" && shelf.unknown_reason && (
                  <div className="unknown-reason">
                    {UNKNOWN_REASON_LABELS[shelf.unknown_reason] ?? shelf.unknown_reason}
                  </div>
                )}

                <div className="shelf-meta tabular">
                  <span>Checked: {formatLocalTime(shelf.observed_at_utc, storeTimezone)}</span>
                  {shelf.confidence_score !== null && (
                    <span>Confidence: {Math.round(shelf.confidence_score * 100)}%</span>
                  )}
                </div>

                <div className="shelf-card-footer">
                  <div className="ref-pills">
                    <span className={`ref-pill ${shelf.has_full_ref ? "ok" : "missing"}`}>
                      {shelf.has_full_ref ? "Full ref ready" : "No full ref"}
                    </span>
                    <span className={`ref-pill ${shelf.has_empty_ref ? "ok" : "missing"}`}>
                      {shelf.has_empty_ref ? "Empty ref ready" : "No empty ref"}
                    </span>
                  </div>
                  {role === "owner" && (
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => setRefZone({ id: shelf.zone_id, name: shelf.zone_name })}
                    >
                      References
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="panel-card" aria-label="Alerts feed">
        <div className="panel-header-row">
          <h3>Alerts feed</h3>
          <div className="filter-group" role="group" aria-label="Alert filter">
            {(["open", "all", "resolved"] as const).map((key) => (
              <button
                key={key}
                type="button"
                className={filter === key ? "filter-btn active" : "filter-btn"}
                onClick={() => setFilter(key)}
              >
                {key === "open" ? "Open" : key === "all" ? "All" : "Resolved"}
              </button>
            ))}
          </div>
        </div>

        {alerts.length === 0 ? (
          <p className="muted-copy">No alerts match this filter.</p>
        ) : (
          <div className="alert-list">
            {alerts.map((alert) => {
              const isOpen = alert.status === "open" || alert.status === "acknowledged";
              return (
                <div className={`alert-row sev-${alert.severity}`} key={alert.id}>
                  <div className="alert-main">
                    <div className="alert-title-line">
                      <strong>{ALERT_TYPE_LABELS[alert.alert_type] ?? alert.alert_type}</strong>
                      <span className="alert-zone">{alert.zone_name ?? alert.camera_name}</span>
                      <span className={`status-tag status-${alert.status}`}>
                        {alert.status.replace("_", " ")}
                      </span>
                    </div>
                    <div className="alert-meta tabular">
                      <span>Opened: {formatLocalTime(alert.opened_at_utc, storeTimezone)}</span>
                      <span>Last confirmed: {formatLocalTime(alert.last_confirmed_at_utc, storeTimezone)}</span>
                      <span>Camera: {alert.camera_name}</span>
                    </div>
                    {alert.resolution_note && (
                      <div className="alert-note">Note: {alert.resolution_note}</div>
                    )}
                  </div>

                  <div className="alert-actions">
                    {alert.blurred_snapshot_url && (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setCropUrl(alert.blurred_snapshot_url)}
                      >
                        View blurred crop
                      </button>
                    )}
                    {isOpen && (
                      <>
                        {alert.status === "open" && (
                          <button
                            type="button"
                            className="btn-secondary"
                            disabled={busyAlertId === alert.id}
                            onClick={() => void handleAction(alert.id, "acknowledge")}
                          >
                            Acknowledge
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn-primary-inline"
                          disabled={busyAlertId === alert.id}
                          onClick={() => void handleAction(alert.id, "resolve")}
                        >
                          Resolve
                        </button>
                        <button
                          type="button"
                          className="btn-secondary"
                          disabled={busyAlertId === alert.id}
                          onClick={() => void handleAction(alert.id, "false_alarm")}
                        >
                          False alarm
                        </button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <p className="shelf-v1-note">
        Notice: Shelf v1 reference comparison can return Unknown during extreme lighting shifts or camera movement; refresh references after fixture changes.
      </p>

      {refZone && (
        <ShelfReferenceCapture
          zoneId={refZone.id}
          zoneName={refZone.name}
          onClose={() => setRefZone(null)}
          onUpdated={loadData}
        />
      )}

      {cropUrl && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Blurred alert snapshot">
          <div className="modal-card modal-wide">
            <div className="modal-header">
              <div>
                <h3>Verification frame (person-blurred)</h3>
                <p className="muted-copy">Saved after mandatory person blurring.</p>
              </div>
              <button type="button" className="btn-secondary" onClick={() => setCropUrl(null)}>
                Close
              </button>
            </div>
            <img src={cropUrl} alt="Person-blurred shelf alert frame" className="ref-preview-large" />
          </div>
        </div>
      )}
    </div>
  );
}
