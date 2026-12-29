import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OverviewPage } from "../OverviewPage";
import { SalesPage } from "../SalesPage";
import { SettingsPage } from "../SettingsPage";
import { ZonesHeatmapPage } from "../ZonesHeatmapPage";

describe("M5 Dashboard Pages", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("OverviewPage renders Unknown gap indicator instead of 0 for offline buckets", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes("/api/v1/cameras/live-status")) {
          return new Response(JSON.stringify([]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(
          JSON.stringify({
            from_date: "2026-12-28",
            to_date: "2026-12-29",
            granularity: "day",
            store_timezone: "Europe/Belgrade",
            totals: {
              visits_inward: 42,
              visits_outward: 39,
              sales_units: "18.000",
              sales_net_amount: "96.50",
              transaction_count: 10,
              valid_camera_minutes: 600,
              unknown_minutes: 60,
            },
            series: [
              {
                bucket: "2026-12-28",
                visits_inward: null,
                visits_outward: null,
                sales_units: "0.000",
                sales_net_amount: "0.00",
                transaction_count: 0,
                valid_camera_minutes: 0,
                unknown_minutes: 60,
                is_unknown: true,
              },
              {
                bucket: "2026-12-29",
                visits_inward: 42,
                visits_outward: 39,
                sales_units: "18.000",
                sales_net_amount: "96.50",
                transaction_count: 10,
                valid_camera_minutes: 600,
                unknown_minutes: 0,
                is_unknown: false,
              },
            ],
          }),
          { status: 200 },
        );
      }),
    );

    render(<OverviewPage storeTimezone="Europe/Belgrade" />);
    expect(await screen.findByText(/1 unknown interval/i)).toBeInTheDocument();
    expect(screen.getByText("Displayed in Europe/Belgrade")).toBeInTheDocument();
    expect(screen.getAllByText("42").length).toBeGreaterThanOrEqual(1);
  });

  it("ZonesHeatmapPage renders spatial heatmap polygons and zone dwell stats", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/heatmap")) {
          return new Response(
            JSON.stringify({
              from_date: "2026-12-01",
              to_date: "2026-12-29",
              store_timezone: "Europe/Belgrade",
              max_stops: 100,
              cameras: [
                {
                  camera_id: "cam-1",
                  camera_name: "Aisle Cam",
                  status: "online",
                  snapshot_url: null,
                  zones: [
                    {
                      zone_id: "z-1",
                      zone_name: "Coffee Bay",
                      zone_type: "shelf",
                      polygon_norm: [[0.1, 0.2], [0.4, 0.2], [0.4, 0.6], [0.1, 0.6]],
                      centroid_norm: [0.25, 0.4],
                      stops_count: 100,
                      engaged_count: 25,
                      intensity: 1.0,
                      is_unknown: false,
                    },
                  ],
                },
              ],
            }),
            { status: 200 },
          );
        }
        return new Response(
          JSON.stringify([
            {
              zone_id: "z-1",
              zone_name: "Coffee Bay",
              zone_type: "shelf",
              camera_id: "cam-1",
              camera_name: "Aisle Cam",
              stops_count: 100,
              engaged_count: 25,
              total_dwell_sec: "800.00",
              avg_dwell_sec: 8.0,
              valid_camera_minutes: 600,
              unknown_minutes: 0,
              is_unknown: false,
            },
          ]),
          { status: 200 },
        );
      }),
    );

    render(<ZonesHeatmapPage storeTimezone="Europe/Belgrade" />);
    expect((await screen.findAllByText("Coffee Bay")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("100")).toBeInTheDocument();
  });

  it("SalesPage renders mandatory non-conversion disclaimer and displays dry-run row errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/sales/comparison")) {
          return new Response(
            JSON.stringify({
              from_date: "2026-12-01",
              to_date: "2026-12-29",
              store_timezone: "Europe/Belgrade",
              store_total_units: "50.000",
              store_total_net_amount: "250.00",
              disclaimer:
                "Zone-level attention vs. units sold — directional comparison only, not an individual conversion rate.",
              rows: [],
            }),
            { status: 200 },
          );
        }
        if (url.includes("/sales/imports?dry_run=true")) {
          return new Response(
            JSON.stringify({
              row_count: 1,
              valid_count: 0,
              error_count: 1,
              duplicate_count: 0,
              is_duplicate_file: false,
              errors: [
                {
                  line_number: 2,
                  column: "unit_price",
                  code: "INVALID_PRICE",
                  message: "unit_price must be >= 0",
                },
              ],
            }),
            { status: 200 },
          );
        }
        return new Response("[]", { status: 200 });
      }),
    );

    render(<SalesPage role="owner" storeTimezone="Europe/Belgrade" />);
    expect(await screen.findByText(/not an individual conversion rate/i)).toBeInTheDocument();

    const fileInput = screen.getByLabelText(/Sales CSV file/i);
    const badFile = new File(["timestamp\nbad"], "bad.csv", { type: "text/csv" });
    await userEvent.upload(fileInput, badFile);
    await userEvent.click(screen.getByRole("button", { name: /Validate \(dry run\)/i }));

    expect(await screen.findByText("INVALID_PRICE")).toBeInTheDocument();
  });

  it("SettingsPage disables edit controls for staff role", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/shopper-notice")) {
          return new Response(
            JSON.stringify({
              title: "Template Shopper Privacy Notice",
              banner: "TEMPLATE — LEGAL REVIEW REQUIRED BEFORE STORE USE",
              legal_review_required: true,
              notice_markdown: "# NOTICE: VIDEO ANALYTICS IN OPERATION\n\nNo facial recognition.",
            }),
            { status: 200 },
          );
        }
        return new Response(
          JSON.stringify({
            id: "s-1",
            name: "Demo Store",
            timezone: "Europe/Belgrade",
            event_retention_days: 30,
            dwell_stop_sec: "3.00",
            dwell_engaged_sec: "15.00",
            save_blurred_alert_snapshots: true,
            open_hours_json: { mon: [["08:00", "20:00"]], closed_dates: [] },
            promo_config_json: {},
            is_demo: true,
          }),
          { status: 200 },
        );
      }),
    );

    render(<SettingsPage role="staff" onStoreUpdated={vi.fn()} />);
    const tzInput = await screen.findByLabelText(/Store timezone/i);
    expect(tzInput).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Save settings/i })).not.toBeInTheDocument();
    expect(
      await screen.findByText(/TEMPLATE — LEGAL REVIEW REQUIRED BEFORE STORE USE/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Print Notice/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download \.md/i })).toBeInTheDocument();
  });
});
