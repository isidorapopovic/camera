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

export interface CameraItem {
  id: string;
  store_id: string;
  name: string;
  source_type: "file" | "rtsp";
  source_ref: string;
  credentials_env_key: string | null;
  target_person_fps: string;
  shelf_check_interval_sec: number;
  status: string;
  last_heartbeat_utc: string | null;
  is_demo: boolean;
  created_at_utc: string;
}

export interface LinkedProduct {
  product_id: string;
  sku: string;
  name: string;
  category: string;
  is_primary: boolean;
}

export type ZoneType = "entrance_line" | "aisle" | "shelf";

export interface ZoneItem {
  id: string;
  store_id: string;
  camera_id: string;
  name: string;
  zone_type: ZoneType;
  polygon_norm: [number, number][];
  inward_vector: [number, number] | null;
  is_active: boolean;
  is_demo: boolean;
  products: LinkedProduct[];
}

export interface ProductItem {
  id: string;
  store_id: string;
  sku: string;
  name: string;
  category: string;
  is_active: boolean;
  is_demo: boolean;
}

export interface SnapshotResult {
  snapshot_url: string;
  width: number;
  height: number;
  blurred_person_count: number;
  is_synthetic_frame: boolean;
  captured_at_utc: string;
}

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, message: string, detail = "") {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = init?.body instanceof FormData;
  const resp = await fetch(path, {
    credentials: "include",
    headers: isFormData
      ? { ...(init?.headers ?? {}) }
      : {
          "Content-Type": "application/json",
          ...(init?.headers ?? {}),
        },
    ...init,
  });
  if (!resp.ok) {
    let detail = "";
    try {
      const errBody = await resp.json();
      if (typeof errBody?.detail === "string") {
        detail = errBody.detail;
      }
    } catch {
      detail = "";
    }
    throw new ApiError(resp.status, `Request failed with status ${resp.status}`, detail);
  }
  if (resp.status === 204) {
    return undefined as T;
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

  listCameras: () => requestJson<CameraItem[]>("/api/v1/cameras"),
  createCamera: (payload: {
    name: string;
    source_type: "file" | "rtsp";
    source_ref: string;
    credentials_env_key?: string | null;
    target_person_fps?: number;
    shelf_check_interval_sec?: number;
  }) =>
    requestJson<CameraItem>("/api/v1/cameras", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteCamera: (id: string) => requestJson<void>(`/api/v1/cameras/${id}`, { method: "DELETE" }),
  captureSnapshot: (cameraId: string, file?: File) => {
    if (file) {
      const fd = new FormData();
      fd.append("file", file);
      return requestJson<SnapshotResult>(`/api/v1/cameras/${cameraId}/snapshot`, {
        method: "POST",
        body: fd,
      });
    }
    return requestJson<SnapshotResult>(`/api/v1/cameras/${cameraId}/snapshot`, {
      method: "POST",
    });
  },

  listZones: (cameraId?: string) =>
    requestJson<ZoneItem[]>(cameraId ? `/api/v1/zones?camera_id=${cameraId}` : "/api/v1/zones"),
  createZone: (payload: {
    camera_id: string;
    name: string;
    zone_type: ZoneType;
    polygon_norm: [number, number][];
    inward_vector: [number, number] | null;
  }) =>
    requestJson<ZoneItem>("/api/v1/zones", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteZone: (id: string) => requestJson<void>(`/api/v1/zones/${id}`, { method: "DELETE" }),
  replaceZoneProducts: (zoneId: string, links: Array<{ product_id: string; is_primary: boolean }>) =>
    requestJson<ZoneItem>(`/api/v1/zones/${zoneId}/products`, {
      method: "PUT",
      body: JSON.stringify(links),
    }),

  listProducts: () => requestJson<ProductItem[]>("/api/v1/products"),
  createProduct: (payload: { sku: string; name: string; category: string }) =>
    requestJson<ProductItem>("/api/v1/products", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
