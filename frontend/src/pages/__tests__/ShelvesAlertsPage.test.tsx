import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ShelvesAlertsPage } from "../ShelvesAlertsPage";

class MockEventSource {
  static instances: MockEventSource[] = [];
  url: string;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners: Record<string, Array<(e: MessageEvent) => void>> = {};

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (e: MessageEvent) => void) {
    this.listeners[type] = this.listeners[type] || [];
    this.listeners[type].push(cb);
  }

  emit(type: string, data: unknown) {
    const evt = { data: JSON.stringify(data) } as MessageEvent;
    for (const cb of this.listeners[type] || []) {
      cb(evt);
    }
  }

  close() {
    /* noop */
  }
}

const SHELVES_FIXTURE = [
  {
    zone_id: "zone-1",
    zone_name: "Coffee Shelf",
    camera_id: "cam-1",
    camera_name: "Aisle Cam 1",
    camera_status: "online",
    state: "unknown",
    confidence_score: null,
    unknown_reason: "occluded_by_person",
    observed_at_utc: "2026-12-29T10:00:00Z",
    has_full_ref: true,
    has_empty_ref: true,
    full_ref_url: "/api/v1/media/references/full.png",
    empty_ref_url: "/api/v1/media/references/empty.png",
    open_alert: null,
  },
];

const ALERTS_FIXTURE = [
  {
    id: "alert-1",
    store_id: "store-1",
    camera_id: "cam-1",
    camera_name: "Aisle Cam 1",
    zone_id: "zone-1",
    zone_name: "Coffee Shelf",
    alert_type: "shelf_low",
    severity: "low",
    status: "open",
    opened_at_utc: "2026-12-29T10:01:00Z",
    last_confirmed_at_utc: "2026-12-29T10:02:00Z",
    acknowledged_at_utc: null,
    resolved_at_utc: null,
    resolution_note: null,
    blurred_snapshot_url: "/api/v1/media/alerts/crop1.png",
    is_demo: true,
  },
];

describe("ShelvesAlertsPage", () => {
  beforeEach(() => {
    MockEventSource.instances = [];
    vi.stubGlobal("EventSource", MockEventSource);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.startsWith("/api/v1/alerts/shelves")) {
          return new Response(JSON.stringify(SHELVES_FIXTURE), { status: 200 });
        }
        if (url.startsWith("/api/v1/alerts/alert-1") && init?.method === "PATCH") {
          return new Response(
            JSON.stringify({ ...ALERTS_FIXTURE[0], status: "false_alarm" }),
            { status: 200 },
          );
        }
        if (url.startsWith("/api/v1/alerts")) {
          return new Response(JSON.stringify(ALERTS_FIXTURE), { status: 200 });
        }
        return new Response("{}", { status: 200 });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders unknown state badge with occlusion reason and never labels shelf empty", async () => {
    render(<ShelvesAlertsPage role="owner" storeTimezone="Europe/Belgrade" />);
    expect((await screen.findAllByText("Coffee Shelf")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText(/Person blocking shelf view/i)).toBeInTheDocument();
    expect(screen.queryByText(/^Empty$/i)).not.toBeInTheDocument();
  });

  it("inserts new open alert from SSE alert_updated without page refresh", async () => {
    render(<ShelvesAlertsPage role="owner" storeTimezone="Europe/Belgrade" />);
    await screen.findAllByText("Coffee Shelf");
    const es = MockEventSource.instances[0];
    expect(es).toBeDefined();
    es.onopen?.();
    es.emit("alert_updated", {
      id: "alert-live-2",
      store_id: "store-1",
      camera_id: "cam-2",
      camera_name: "Beverage Cam",
      zone_id: "zone-2",
      zone_name: "Tea Shelf",
      alert_type: "shelf_empty",
      severity: "empty",
      status: "open",
      opened_at_utc: "2026-12-29T10:05:00Z",
      last_confirmed_at_utc: "2026-12-29T10:05:00Z",
      acknowledged_at_utc: null,
      resolved_at_utc: null,
      resolution_note: null,
      blurred_snapshot_url: null,
      is_demo: true,
    });
    expect(await screen.findByText("Tea Shelf")).toBeInTheDocument();
    expect(screen.getByText("Shelf empty")).toBeInTheDocument();
  });

  it("sends PATCH false_alarm action when False Alarm button is clicked", async () => {
    render(<ShelvesAlertsPage role="owner" storeTimezone="Europe/Belgrade" />);
    const btn = await screen.findByRole("button", { name: "False alarm" });
    await userEvent.click(btn);
    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith(
        "/api/v1/alerts/alert-1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ action: "false_alarm" }),
        }),
      );
    });
  });

  it("allows staff to triage alerts while hiding owner-only References capture button", async () => {
    render(<ShelvesAlertsPage role="staff" storeTimezone="Europe/Belgrade" />);
    expect(await screen.findByRole("button", { name: "Acknowledge" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resolve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "False alarm" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "References" })).not.toBeInTheDocument();
  });
});
