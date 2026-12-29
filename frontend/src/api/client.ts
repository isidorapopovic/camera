export interface UserProfile {
  id: string;
  store_id: string;
  email: string;
  role: "owner" | "staff";
  is_active: boolean;
}

export interface StoreProfile {
  id: string;
  name: string;
  timezone: string;
  event_retention_days: number;
  dwell_stop_sec: string;
  dwell_engaged_sec: string;
  save_blurred_alert_snapshots: boolean;
  is_demo: boolean;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!resp.ok) {
    throw new ApiError(resp.status, `Request failed with status ${resp.status}`);
  }
  return (await resp.json()) as T;
}

export const api = {
  me: () => requestJson<UserProfile>("/api/v1/auth/me"),
  login: (email: string, password: string) =>
    requestJson<UserProfile>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  logout: () => requestJson<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" }),
  currentStore: () => requestJson<StoreProfile>("/api/v1/stores/current"),
};
