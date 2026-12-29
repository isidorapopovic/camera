import type { StoreProfile } from "../api/client";

interface PlaceholderPageProps {
  title: string;
  milestone: string;
  description: string;
  store: StoreProfile;
}

export function PlaceholderPage({ title, milestone, description, store }: PlaceholderPageProps) {
  return (
    <section className="placeholder-panel">
      <h2>{title}</h2>
      <p>
        {description} This view is a placeholder shell — scheduled for{" "}
        <strong>Milestone {milestone}</strong>.
      </p>

      <dl className="status-grid tabular">
        <div className="status-item">
          <dt>Store mode</dt>
          <dd>{store.is_demo ? "Synthetic demo data" : "Live store"}</dd>
        </div>
        <div className="status-item">
          <dt>Display timezone</dt>
          <dd>{store.timezone}</dd>
        </div>
        <div className="status-item">
          <dt>Stop / Engaged dwell</dt>
          <dd>
            {store.dwell_stop_sec}s / {store.dwell_engaged_sec}s
          </dd>
        </div>
        <div className="status-item">
          <dt>Blurred alert snapshots</dt>
          <dd>{store.save_blurred_alert_snapshots ? "Enabled (blurred)" : "Disabled"}</dd>
        </div>
      </dl>
    </section>
  );
}
