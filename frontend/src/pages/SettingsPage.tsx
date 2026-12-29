import { type FormEvent, useEffect, useState } from "react";
import { api, type ShopperNoticeTemplate, type StoreProfile } from "../api/client";

interface SettingsPageProps {
  role: "owner" | "staff";
  onStoreUpdated: (next: StoreProfile) => void;
}

export function SettingsPage({ role, onStoreUpdated }: SettingsPageProps) {
  const [name, setName] = useState("");
  const [timezone, setTimezone] = useState("Europe/Belgrade");
  const [retentionDays, setRetentionDays] = useState(30);
  const [dwellStopSec, setDwellStopSec] = useState(3);
  const [dwellEngagedSec, setDwellEngagedSec] = useState(15);
  const [saveAlertSnapshots, setSaveAlertSnapshots] = useState(true);
  const [closedDatesText, setClosedDatesText] = useState("");
  const [openHoursRaw, setOpenHoursRaw] = useState<Record<string, unknown>>({});
  const [notice, setNotice] = useState<ShopperNoticeTemplate | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canEdit = role === "owner";

  useEffect(() => {
    void (async () => {
      try {
        const s = await api.getSettings();
        setName(s.name);
        setTimezone(s.timezone);
        setRetentionDays(s.event_retention_days);
        setDwellStopSec(Number(s.dwell_stop_sec));
        setDwellEngagedSec(Number(s.dwell_engaged_sec));
        setSaveAlertSnapshots(s.save_blurred_alert_snapshots);
        setOpenHoursRaw(s.open_hours_json || {});
        const cd = (s.open_hours_json?.closed_dates as string[] | undefined) ?? [];
        setClosedDatesText(cd.join(", "));
      } catch {
        setError("Could not load store settings.");
      } finally {
        setLoading(false);
      }
      try {
        const tpl = await api.getShopperNotice();
        setNotice(tpl);
      } catch {
        // Non-blocking: settings remain usable even if notice template endpoint fails.
      }
    })();
  }, []);

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    if (!canEdit) return;
    setSaving(true);
    setMsg(null);
    setError(null);
    const closedDates = closedDatesText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      const updated = await api.updateSettings({
        name: name.trim(),
        timezone: timezone.trim(),
        event_retention_days: Number(retentionDays),
        dwell_stop_sec: Number(dwellStopSec),
        dwell_engaged_sec: Number(dwellEngagedSec),
        save_blurred_alert_snapshots: saveAlertSnapshots,
        open_hours_json: {
          ...openHoursRaw,
          closed_dates: closedDates,
        },
      });
      onStoreUpdated({
        id: updated.id,
        name: updated.name,
        timezone: updated.timezone,
        event_retention_days: updated.event_retention_days,
        dwell_stop_sec: updated.dwell_stop_sec,
        dwell_engaged_sec: updated.dwell_engaged_sec,
        save_blurred_alert_snapshots: updated.save_blurred_alert_snapshots,
        is_demo: updated.is_demo,
      });
      setMsg("Settings saved.");
    } catch {
      setError("Could not save settings. Check timezone format and dwell thresholds.");
    } finally {
      setSaving(false);
    }
  }

  function handleDownloadNotice() {
    if (!notice) return;
    const blob = new Blob([notice.notice_markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "shopper-notice-template.md";
    a.click();
    URL.revokeObjectURL(url);
  }

  function handlePrintNotice() {
    window.print();
  }

  return (
    <div className="dash-page">
      <div className="section-header-row">
        <div>
          <h2>Settings</h2>
          <p className="muted-copy">
            Store timezone, privacy retention, dwell thresholds, holiday closures, and blurred alert snapshot policy.
          </p>
        </div>
      </div>

      {loading ? (
        <p className="muted-copy">Loading settings...</p>
      ) : (
        <form className="panel-card settings-form" onSubmit={(e) => void handleSave(e)}>
          {error && <div className="form-error">{error}</div>}
          {msg && <div className="form-success">{msg}</div>}

          <div className="settings-grid">
            <label className="form-field">
              <span>Store name</span>
              <input
                type="text"
                value={name}
                disabled={!canEdit}
                onChange={(e) => setName(e.target.value)}
              />
            </label>

            <label className="form-field">
              <span>Store timezone (IANA)</span>
              <input
                type="text"
                aria-label="Store timezone"
                value={timezone}
                disabled={!canEdit}
                onChange={(e) => setTimezone(e.target.value)}
              />
            </label>

            <label className="form-field">
              <span>Event retention (days)</span>
              <input
                type="number"
                min={1}
                max={365}
                value={retentionDays}
                disabled={!canEdit}
                onChange={(e) => setRetentionDays(Number(e.target.value))}
              />
            </label>

            <label className="form-field">
              <span>Stop threshold (seconds)</span>
              <input
                type="number"
                step="0.5"
                min={0.5}
                value={dwellStopSec}
                disabled={!canEdit}
                onChange={(e) => setDwellStopSec(Number(e.target.value))}
              />
            </label>

            <label className="form-field">
              <span>Engaged threshold (seconds)</span>
              <input
                type="number"
                step="0.5"
                min={0.5}
                value={dwellEngagedSec}
                disabled={!canEdit}
                onChange={(e) => setDwellEngagedSec(Number(e.target.value))}
              />
            </label>

            <label className="form-field">
              <span>Closed dates (YYYY-MM-DD, comma-separated)</span>
              <input
                type="text"
                value={closedDatesText}
                disabled={!canEdit}
                placeholder="2026-12-25, 2027-01-01"
                onChange={(e) => setClosedDatesText(e.target.value)}
              />
            </label>
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={saveAlertSnapshots}
              disabled={!canEdit}
              onChange={(e) => setSaveAlertSnapshots(e.target.checked)}
            />
            <span>
              Save optional alert verification snapshots (only after mandatory person blurring; auto-purged by retention window)
            </span>
          </label>

          {canEdit ? (
            <div className="settings-actions">
              <button type="submit" className="btn-primary-inline" disabled={saving}>
                {saving ? "Saving..." : "Save settings"}
              </button>
            </div>
          ) : (
            <p className="muted-copy">Read-only view for staff role. Contact store owner to modify settings.</p>
          )}
        </form>
      )}

      {notice && (
        <section className="panel-card notice-panel" aria-label="Shopper Privacy Notice Template">
          <div className="notice-banner" role="alert">
            {notice.banner}
          </div>
          <div className="section-header-row">
            <div>
              <h3>{notice.title}</h3>
              <p className="muted-copy">
                Adapt placeholders with qualified legal counsel before displaying signage in a real store.
              </p>
            </div>
            <div className="notice-actions">
              <button type="button" className="btn-secondary" onClick={handlePrintNotice}>
                Print Notice
              </button>
              <button type="button" className="btn-primary-inline" onClick={handleDownloadNotice}>
                Download .md
              </button>
            </div>
          </div>
          <pre className="notice-preview">{notice.notice_markdown}</pre>
        </section>
      )}
    </div>
  );
}
