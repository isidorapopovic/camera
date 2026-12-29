import { useCallback, useEffect, useState } from "react";
import { api, type PromotionSuggestionItem } from "../api/client";
import { PromotionEvidenceCard } from "../components/PromotionEvidenceCard";

interface PromotionsPageProps {
  role: "owner" | "staff";
  storeTimezone: string;
}

export function PromotionsPage({ role, storeTimezone }: PromotionsPageProps) {
  const [items, setItems] = useState<PromotionSuggestionItem[]>([]);
  const [filter, setFilter] = useState<"pending" | "approved" | "rejected" | "all">("pending");
  const [insufficientReasons, setInsufficientReasons] = useState<string[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canManage = role === "owner";

  const load = useCallback(async () => {
    try {
      const rows = await api.listPromotions(filter === "all" ? undefined : filter);
      setItems(rows);
      setError(null);
    } catch {
      setError("Could not load promotion suggestions.");
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleGenerate() {
    setGenerating(true);
    setError(null);
    setInsufficientReasons(null);
    try {
      const res = await api.generatePromotions();
      if (res.status === "insufficient_data") {
        setInsufficientReasons(res.reasons);
      } else {
        setFilter("pending");
        setItems(res.suggestions);
      }
    } catch {
      setError("Could not run promotion rule generation.");
    } finally {
      setGenerating(false);
    }
  }

  async function handleDecide(id: string, action: "approve" | "reject", note?: string) {
    setError(null);
    try {
      await api.decidePromotion(id, action, note);
      await load();
    } catch {
      setError("Could not record promotion decision.");
    }
  }

  return (
    <div className="dash-page">
      <div className="section-header-row">
        <div>
          <h2>Promotions</h2>
          <p className="muted-copy">
            Explainable rule-based suggestions only — nothing is applied automatically without owner approval.
          </p>
        </div>
        <div className="toolbar-inline">
          {canManage && (
            <button
              type="button"
              className="btn-primary-inline"
              disabled={generating}
              onClick={() => void handleGenerate()}
            >
              {generating ? "Evaluating rules..." : "Generate suggestions"}
            </button>
          )}
        </div>
      </div>

      <div className="controls-bar">
        <div className="filter-group" role="group" aria-label="Promotion status filter">
          {(["pending", "approved", "rejected", "all"] as const).map((key) => (
            <button
              key={key}
              type="button"
              className={filter === key ? "filter-btn active" : "filter-btn"}
              onClick={() => setFilter(key)}
            >
              {key === "pending"
                ? "Pending"
                : key === "approved"
                  ? "Approved"
                  : key === "rejected"
                    ? "Rejected"
                    : "All"}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="form-error">{error}</div>}

      {insufficientReasons && (
        <div className="insufficient-box" role="status">
          <strong>Insufficient data — zero suggestions generated</strong>
          <ul>
            {insufficientReasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </div>
      )}

      {loading ? (
        <p className="muted-copy">Loading suggestions...</p>
      ) : items.length === 0 ? (
        <div className="panel-card">
          <p className="muted-copy">
            No suggestions match this filter.{canManage ? " Click Generate suggestions to evaluate recent store data." : ""}
          </p>
        </div>
      ) : (
        <div className="promo-list">
          {items.map((item) => (
            <PromotionEvidenceCard
              key={item.id}
              suggestion={item}
              canDecide={canManage}
              storeTimezone={storeTimezone}
              onDecide={handleDecide}
            />
          ))}
        </div>
      )}
    </div>
  );
}
