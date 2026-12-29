import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PromotionsPage } from "../PromotionsPage";

const SUGGESTIONS_FIXTURE = [
  {
    id: "promo-1",
    store_id: "store-1",
    zone_id: "z-coffee",
    zone_name: "Premium Coffee Shelf",
    product_id: "p-1",
    product_name: "Single-Origin Espresso 500g",
    product_sku: "SKU-COF-1",
    rule_code: "HIGH_DWELL_LOW_SALES",
    status: "pending",
    title: "Review price or test promo: Premium Coffee Shelf",
    recommendation_text: "Shoppers stop frequently but buy relatively few linked units.",
    window_start_utc: "2026-12-15T10:00:00Z",
    window_end_utc: "2026-12-29T10:00:00Z",
    sample_size_json: { stops_count: 184, engaged_count: 62, units_sold: 11, uptime_pct: 94.0 },
    evidence_json: {
      observed_metrics: { zone_stops_14d: 184, store_median_stops_14d: 95, units_per_100_stops: 5.98 },
      thresholds: { min_stops: 50, dwell_ratio_min: 1.5, sales_ratio_max: 0.5 },
      explanation: "Zone recorded 1.94x store median stops while averaging 5.98 units per 100 stops.",
    },
    comparison_disclaimer:
      "Directional zone-level evidence only, not an individual conversion rate. Do not claim a promotion worked without a matched comparison period.",
    decided_at_utc: null,
    decision_note: null,
    created_at_utc: "2026-12-29T10:00:00Z",
    is_demo: true,
  },
];

describe("PromotionsPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders insufficient_data explanation clearly when generation returns insufficient data", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/generate")) {
          return new Response(
            JSON.stringify({
              status: "insufficient_data",
              reasons: ["Need at least 14 valid open days in the last 14 days (found 6)."],
              created_count: 0,
              expired_count: 0,
              suggestions: [],
            }),
            { status: 200 },
          );
        }
        return new Response("[]", { status: 200 });
      }),
    );

    render(<PromotionsPage role="owner" storeTimezone="Europe/Belgrade" />);
    const btn = await screen.findByRole("button", { name: /Generate suggestions/i });
    await userEvent.click(btn);
    expect(await screen.findByText(/Need at least 14 valid open days/i)).toBeInTheDocument();
  });

  it("displays evidence metrics, sample size, date window, and mandatory comparison disclaimer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(SUGGESTIONS_FIXTURE), { status: 200 })),
    );

    render(<PromotionsPage role="owner" storeTimezone="Europe/Belgrade" />);
    expect(await screen.findByText(/Review price or test promo: Premium Coffee Shelf/i)).toBeInTheDocument();
    expect(screen.getByText(/184 stops/i)).toBeInTheDocument();
    expect(screen.getByText(/without a matched comparison period/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });

  it("hides Generate, Approve, and Reject controls for staff role", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(SUGGESTIONS_FIXTURE), { status: 200 })),
    );

    render(<PromotionsPage role="staff" storeTimezone="Europe/Belgrade" />);
    expect(await screen.findByText(/Review price or test promo: Premium Coffee Shelf/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Generate suggestions/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });
});
