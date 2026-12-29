import { useState } from "react";
import type { PromotionSuggestionItem } from "../api/client";

const RULE_META: Record<string, { label: string; badgeClass: string }> = {
  FREQUENT_STOCKOUT_NO_PROMO: { label: "Restock — do not promote", badgeClass: "rule-stockout" },
  HIGH_DWELL_LOW_SALES: { label: "Review price or promo", badgeClass: "rule-dwell" },
  QUIET_HOURS_OFFER: { label: "Quiet hours offer", badgeClass: "rule-quiet" },
};

function fmtDate(isoUtc: string, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone,
      day: "2-digit",
      month: "short",
      year: "numeric",
    }).format(new Date(isoUtc));
  } catch {
    return isoUtc.slice(0, 10);
  }
}

function sampleSummary(sample: Record<string, unknown>): string {
  const parts: string[] = [];
  if (typeof sample.stops_count === "number") parts.push(`${sample.stops_count} stops`);
  if (typeof sample.engaged_count === "number") parts.push(`${sample.engaged_count} engaged`);
  if (typeof sample.units_sold === "number") parts.push(`${sample.units_sold} units sold`);
  if (typeof sample.confirmed_empty_alerts_14d === "number")
    parts.push(`${sample.confirmed_empty_alerts_14d} confirmed empty alerts`);
  if (typeof sample.matching_weekdays === "number")
    parts.push(`${sample.matching_weekdays} matching weekdays`);
  if (typeof sample.uptime_pct === "number") parts.push(`${sample.uptime_pct}% uptime`);
  return parts.join(" · ");
}

interface PromotionEvidenceCardProps {
  suggestion: PromotionSuggestionItem;
  canDecide: boolean;
  storeTimezone: string;
  onDecide: (id: string, action: "approve" | "reject", note?: string) => Promise<void>;
}

export function PromotionEvidenceCard({
  suggestion,
  canDecide,
  storeTimezone,
  onDecide,
}: PromotionEvidenceCardProps) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const meta = RULE_META[suggestion.rule_code] ?? {
    label: suggestion.rule_code,
    badgeClass: "rule-quiet",
  };
  const isPending = suggestion.status === "pending";
  const observed = suggestion.evidence_json?.observed_metrics ?? {};
  const thresholds = suggestion.evidence_json?.thresholds ?? {};

  async function handle(action: "approve" | "reject") {
    setBusy(true);
    try {
      await onDecide(suggestion.id, action, note.trim() || undefined);
      setNote("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className={`promo-card ${meta.badgeClass}`}>
      <div className="promo-header">
        <div>
          <div className="promo-badges">
            <span className={`rule-badge ${meta.badgeClass}`}>{meta.label}</span>
            <span className={`status-tag status-${suggestion.status}`}>
              {suggestion.status}
            </span>
          </div>
          <h3>{suggestion.title}</h3>
        </div>
        <div className="promo-window tabular">
          {fmtDate(suggestion.window_start_utc, storeTimezone)} –{" "}
          {fmtDate(suggestion.window_end_utc, storeTimezone)}
        </div>
      </div>

      <p className="promo-recommendation">{suggestion.recommendation_text}</p>

      {(suggestion.zone_name || suggestion.product_name) && (
        <div className="promo-targets">
          {suggestion.zone_name && <span>Zone: <strong>{suggestion.zone_name}</strong></span>}
          {suggestion.product_name && (
            <span>
              Product: <strong>{suggestion.product_name}</strong>
              {suggestion.product_sku ? ` (${suggestion.product_sku})` : ""}
            </span>
          )}
        </div>
      )}

      {suggestion.evidence_json?.explanation && (
        <p className="promo-explanation">{suggestion.evidence_json.explanation}</p>
      )}

      <div className="promo-sample tabular">
        <strong>Sample size:</strong> {sampleSummary(suggestion.sample_size_json) || "Recorded"}
      </div>

      <div className="evidence-grid tabular">
        <div>
          <div className="evidence-heading">Observed metrics</div>
          <ul>
            {Object.entries(observed).map(([k, v]) => (
              <li key={k}>
                <span>{k.replace(/_/g, " ")}:</span> <strong>{String(v)}</strong>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <div className="evidence-heading">Rule thresholds</div>
          <ul>
            {Object.entries(thresholds).map(([k, v]) => (
              <li key={k}>
                <span>{k.replace(/_/g, " ")}:</span> <strong>{String(v)}</strong>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="promo-disclaimer" role="note">
        {suggestion.comparison_disclaimer}
      </div>

      {suggestion.decision_note && (
        <div className="alert-note">Decision note: {suggestion.decision_note}</div>
      )}

      {canDecide && isPending && (
        <div className="promo-actions">
          <input
            type="text"
            placeholder="Optional decision note..."
            aria-label={`Decision note for ${suggestion.title}`}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button
            type="button"
            className="btn-primary-inline"
            disabled={busy}
            onClick={() => void handle("approve")}
          >
            Approve
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={() => void handle("reject")}
          >
            Reject
          </button>
        </div>
      )}
    </article>
  );
}
