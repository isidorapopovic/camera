import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("ShelfSense AuthShell", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows login screen when unauthenticated", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({ detail: "Authentication required" }, 401),
    );
    render(<App />);
    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeInTheDocument();
  });

  it("shows plain error on invalid credentials without leaking backend body", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(mockJsonResponse({ detail: "Authentication required" }, 401))
      .mockResolvedValueOnce(mockJsonResponse({ detail: "internal traceback secret" }, 401));

    render(<App />);
    const emailInput = await screen.findByLabelText(/email/i);
    const passwordInput = screen.getByLabelText(/password/i);
    await userEvent.type(emailInput, "owner@demo.shelfsense.local");
    await userEvent.type(passwordInput, "wrong-pass");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid email or password/i);
    expect(screen.getByRole("alert")).not.toHaveTextContent(/internal traceback secret/i);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("renders persistent SYNTHETIC DEMO MODE banner and allows sign out", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        mockJsonResponse({
          id: "u1",
          store_id: "s1",
          email: "owner@demo.shelfsense.local",
          role: "owner",
          is_active: true,
        }),
      )
      .mockResolvedValueOnce(
        mockJsonResponse({
          id: "s1",
          name: "ShelfSense Demo Market",
          timezone: "Europe/Belgrade",
          event_retention_days: 30,
          dwell_stop_sec: "3.00",
          dwell_engaged_sec: "15.00",
          save_blurred_alert_snapshots: true,
          is_demo: true,
        }),
      )
      .mockResolvedValueOnce(mockJsonResponse({ ok: true }));

    render(<App />);
    expect(await screen.findByText(/SYNTHETIC DEMO MODE/i)).toBeInTheDocument();
    expect(screen.getByText(/ShelfSense Demo Market/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Europe\/Belgrade/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Milestone M5/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /sign out/i }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: /sign in/i })).toBeInTheDocument();
    });
  });
});
