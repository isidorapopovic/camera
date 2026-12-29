import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  clientToNorm,
  computeUnitNormal,
  normToCanvas,
  validateDraftZone,
} from "../zoneGeometry";
import { CamerasSetupPage } from "../../pages/CamerasSetupPage";

describe("zoneGeometry helpers", () => {
  it("round-trips normalized coordinates cleanly across resized viewports", () => {
    const rectLarge = { left: 100, top: 50, width: 1280, height: 720 };
    const norm = clientToNorm(740, 410, rectLarge);
    expect(norm[0]).toBeCloseTo(0.5, 4);
    expect(norm[1]).toBeCloseTo(0.5, 4);

    const smallPx = normToCanvas(norm, 640, 360);
    expect(smallPx[0]).toBeCloseTo(320, 1);
    expect(smallPx[1]).toBeCloseTo(180, 1);

    // Clamps outside clicks safely into [0, 1]
    expect(clientToNorm(0, 0, rectLarge)).toEqual([0, 0]);
    expect(clientToNorm(2000, 1200, rectLarge)).toEqual([1, 1]);
  });

  it("computes unit-length perpendicular normal and flips cleanly", () => {
    const [nx, ny] = computeUnitNormal([0.1, 0.5], [0.9, 0.5], false);
    expect(Math.hypot(nx, ny)).toBeCloseTo(1.0, 6);
    expect(Math.abs(nx)).toBeCloseTo(0.0, 6);
    expect(Math.abs(ny)).toBeCloseTo(1.0, 6);

    const [fx, fy] = computeUnitNormal([0.1, 0.5], [0.9, 0.5], true);
    expect(fx).toBeCloseTo(-nx, 6);
    expect(fy).toBeCloseTo(-ny, 6);
  });

  it("validates entrance_line vs aisle/shelf vertex rules", () => {
    expect(validateDraftZone("entrance_line", [[0.1, 0.5]])).toMatch(/2 points/i);
    expect(validateDraftZone("entrance_line", [[0.1, 0.5], [0.9, 0.5]])).toBeNull();
    expect(validateDraftZone("aisle", [[0.1, 0.1], [0.5, 0.1]])).toMatch(/at least 3/i);
    expect(validateDraftZone("shelf", [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]])).toBeNull();
  });
});

describe("CamerasSetupPage RBAC", () => {
  it("hides write controls for staff role", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: "c1",
              store_id: "s1",
              name: "Front Entrance (Demo)",
              source_type: "file",
              source_ref: "local_clips/demo.mp4",
              credentials_env_key: null,
              target_person_fps: "6.00",
              shelf_check_interval_sec: 45,
              status: "online",
              last_heartbeat_utc: null,
              is_demo: true,
              created_at_utc: "2026-12-29T10:00:00Z",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify([]), { status: 200, headers: { "Content-Type": "application/json" } }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify([]), { status: 200, headers: { "Content-Type": "application/json" } }),
      );

    render(<CamerasSetupPage role="staff" />);
    const matches = await screen.findAllByText(/Front Entrance \(Demo\)/i);
    expect(matches.length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByRole("button", { name: /add camera/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /capture frame/i })).not.toBeInTheDocument();
  });
});
