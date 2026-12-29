import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type LiveCameraStatusItem } from "../../api/client";
import { LiveCameraWall } from "../LiveCameraWall";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    api: {
      ...actual.api,
      listCamerasLiveStatus: vi.fn(),
    },
  };
});

const mockedList = vi.mocked(api.listCamerasLiveStatus);

describe("LiveCameraWall", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders live MJPEG stream, toggles HUD while keeping blur locked ON, and opens inspector modal", async () => {
    const cam: LiveCameraStatusItem = {
      camera_id: "cam-live-1",
      camera_name: "Sandbox: store-aisle-detection",
      source_type: "file",
      status: "online",
      is_demo: false,
      is_live: true,
      frame_age_sec: 0.4,
      preview_fps: 2.5,
      active_tracks: 3,
      last_heartbeat_utc: "2026-12-29T13:00:00Z",
      last_snapshot_url: "/api/v1/media/snapshots/cam.png",
      zones: [
        {
          id: "z-shelf",
          name: "Shelf A",
          zone_type: "shelf",
          polygon_norm: [
            [0.78, 0.04],
            [0.98, 0.04],
            [0.98, 0.28],
            [0.78, 0.28],
          ],
          inward_vector: null,
          shelf_state: "empty",
        },
      ],
      shelf_states: { "z-shelf": "empty" },
    };
    mockedList.mockResolvedValue([cam]);

    render(<LiveCameraWall storeTimezone="Europe/Belgrade" />);

    const img = (await screen.findByAltText(/Sandbox: store-aisle-detection live feed/i)) as HTMLImageElement;
    expect(img.getAttribute("src")).toContain("/api/v1/cameras/cam-live-1/live.mjpeg?hud=true");
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(screen.getByText(/Person blur: LOCKED ON/i)).toBeInTheDocument();

    // Toggle HUD overlays OFF — person blur stays locked ON
    fireEvent.click(screen.getByRole("button", { name: /HUD overlays: ON/i }));
    await waitFor(() => {
      expect(img.getAttribute("src")).toContain("/api/v1/cameras/cam-live-1/live.mjpeg?hud=false");
    });
    expect(screen.getByText(/Person blur: LOCKED ON/i)).toBeInTheDocument();

    // Open Live Inspector Modal
    fireEvent.click(screen.getByRole("button", { name: /Inspect Sandbox: store-aisle-detection/i }));
    expect(screen.getByRole("dialog", { name: /Live camera inspector/i })).toBeInTheDocument();
    expect(screen.getByText("Shelf A")).toBeInTheDocument();
  });

  it("renders synthetic demo simulation badge when demo camera has no live worker", async () => {
    const demoCam: LiveCameraStatusItem = {
      camera_id: "cam-demo-1",
      camera_name: "Entrance & Center Aisle",
      source_type: "file",
      status: "online",
      is_demo: true,
      is_live: false,
      frame_age_sec: null,
      preview_fps: null,
      active_tracks: 0,
      last_heartbeat_utc: "2026-12-29T13:00:00Z",
      last_snapshot_url: null,
      zones: [
        {
          id: "z-snacks",
          name: "Party Snacks Shelf",
          zone_type: "shelf",
          polygon_norm: [
            [0.62, 0.14],
            [0.92, 0.14],
            [0.92, 0.36],
            [0.62, 0.36],
          ],
          inward_vector: null,
          shelf_state: "empty",
        },
        {
          id: "z-coffee",
          name: "Premium Coffee Shelf",
          zone_type: "shelf",
          polygon_norm: [
            [0.10, 0.14],
            [0.42, 0.14],
            [0.42, 0.36],
            [0.10, 0.36],
          ],
          inward_vector: null,
          shelf_state: "full",
        },
      ],
      shelf_states: { "z-snacks": "empty", "z-coffee": "full" },
    };
    mockedList.mockResolvedValue([demoCam]);

    render(<LiveCameraWall storeTimezone="Europe/Belgrade" />);

    expect(await screen.findByText("SYNTHETIC DEMO SIMULATION")).toBeInTheDocument();
    expect(screen.getByTestId("synthetic-feed-cam-demo-1")).toBeInTheDocument();
  });

  it("renders honest offline states for non-demo cameras with and without snapshot", async () => {
    mockedList.mockResolvedValue([
      {
        camera_id: "cam-off-snap",
        camera_name: "Aisle Cam Snap",
        source_type: "rtsp",
        status: "offline",
        is_demo: false,
        is_live: false,
        frame_age_sec: null,
        preview_fps: null,
        active_tracks: 0,
        last_heartbeat_utc: null,
        last_snapshot_url: "/api/v1/media/snapshots/last.png",
        zones: [],
        shelf_states: {},
      },
      {
        camera_id: "cam-off-empty",
        camera_name: "Backroom Cam",
        source_type: "rtsp",
        status: "offline",
        is_demo: false,
        is_live: false,
        frame_age_sec: null,
        preview_fps: null,
        active_tracks: 0,
        last_heartbeat_utc: null,
        last_snapshot_url: null,
        zones: [],
        shelf_states: {},
      },
    ]);

    render(<LiveCameraWall storeTimezone="Europe/Belgrade" />);

    expect(await screen.findByText("STATIC SNAPSHOT — WORKER OFFLINE")).toBeInTheDocument();
    expect(screen.getByText("OFFLINE / NO LIVE STREAM (UNKNOWN)")).toBeInTheDocument();
  });
});
