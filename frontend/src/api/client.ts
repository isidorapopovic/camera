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

export interface LiveCameraZone {
  id: string;
  name: string;
  zone_type: ZoneType;
  polygon_norm: [number, number][];
  inward_vector: [number, number] | null;
  shelf_state: "full" | "low" | "empty" | "unknown" | null;
}

export interface LiveCameraStatusItem {
  camera_id: string;
  camera_name: string;
  source_type: "file" | "rtsp";
  status: string;
  is_demo: boolean;
  is_live: boolean;
  frame_age_sec: number | null;
  preview_fps: number | null;
  active_tracks: number;
  last_heartbeat_utc: string | null;
  last_snapshot_url: string | null;
  zones: LiveCameraZone[];
  shelf_states: Record<string, string>;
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

export interface ShelfReferenceItem {
  id: string;
  zone_id: string;
  reference_type: "full" | "empty";
  image_url: string;
  checksum_sha256: string;
  captured_at_utc: string;
  is_active: boolean;
  blurred_person_count?: number;
  is_synthetic_frame?: boolean;
}

export interface AlertItem {
  id: string;
  store_id: string;
  camera_id: string;
  camera_name: string;
  zone_id: string | null;
  zone_name: string | null;
  alert_type: string;
  severity: string;
  status: string;
  opened_at_utc: string;
  last_confirmed_at_utc: string;
  acknowledged_at_utc: string | null;
  resolved_at_utc: string | null;
  resolution_note: string | null;
  blurred_snapshot_url: string | null;
  is_demo: boolean;
}

export interface ShelfStatusItem {
  zone_id: string;
  zone_name: string;
  camera_id: string;
  camera_name: string;
  camera_status: string;
  state: "full" | "low" | "empty" | "unknown";
  confidence_score: number | null;
  unknown_reason: string | null;
  observed_at_utc: string | null;
  has_full_ref: boolean;
  has_empty_ref: boolean;
  full_ref_url: string | null;
  empty_ref_url: string | null;
  open_alert: AlertItem | null;
}

export interface OverviewSeriesPoint {
  bucket: string;
  visits_inward: number | null;
  visits_outward: number | null;
  sales_units: string;
  sales_net_amount: string;
  transaction_count: number;
  valid_camera_minutes: number;
  unknown_minutes: number;
  is_unknown: boolean;
}

export interface OverviewData {
  from_date: string;
  to_date: string;
  granularity: "hour" | "day" | "month";
  store_timezone: string;
  totals: {
    visits_inward: number;
    visits_outward: number;
    sales_units: string;
    sales_net_amount: string;
    transaction_count: number;
    valid_camera_minutes: number;
    unknown_minutes: number;
  };
  series: OverviewSeriesPoint[];
}

export interface ZoneSummaryRow {
  zone_id: string;
  zone_name: string;
  zone_type: string;
  camera_id: string;
  camera_name: string;
  stops_count: number;
  engaged_count: number;
  total_dwell_sec: string;
  avg_dwell_sec: number | null;
  valid_camera_minutes: number;
  unknown_minutes: number;
  is_unknown: boolean;
}

export interface HeatmapZone {
  zone_id: string;
  zone_name: string;
  zone_type: string;
  polygon_norm: [number, number][];
  centroid_norm: [number, number];
  stops_count: number;
  engaged_count: number;
  intensity: number;
  is_unknown: boolean;
}

export interface HeatmapCamera {
  camera_id: string;
  camera_name: string;
  status: string;
  snapshot_url: string | null;
  zones: HeatmapZone[];
}

export interface HeatmapData {
  from_date: string;
  to_date: string;
  store_timezone: string;
  max_stops: number;
  cameras: HeatmapCamera[];
}

export interface SalesRowError {
  line_number: number;
  column: string;
  code: string;
  message: string;
}

export interface SalesDryRunResult {
  row_count: number;
  valid_count: number;
  error_count: number;
  duplicate_count: number;
  is_duplicate_file: boolean;
  errors: SalesRowError[];
}

export interface SalesImportBatch {
  id: string;
  filename: string;
  file_sha256: string;
  row_count: number;
  imported_count: number;
  duplicate_count: number;
  error_count: number;
  status: string;
  imported_at_utc: string;
}

export interface SalesComparisonRow {
  zone_id: string;
  zone_name: string;
  zone_type: string;
  stops_count: number;
  engaged_count: number;
  units_sold: string;
  net_amount: string;
  units_per_100_stops: number | null;
  is_unknown: boolean;
  shared_sku_count: number;
  secondary_sku_count: number;
  shared_badge: string | null;
}

export interface SalesComparisonData {
  from_date: string;
  to_date: string;
  store_timezone: string;
  store_total_units: string;
  store_total_net_amount: string;
  disclaimer: string;
  rows: SalesComparisonRow[];
}

export interface StoreSettings {
  id: string;
  name: string;
  timezone: string;
  event_retention_days: number;
  dwell_stop_sec: string;
  dwell_engaged_sec: string;
  save_blurred_alert_snapshots: boolean;
  open_hours_json: Record<string, unknown>;
  promo_config_json: Record<string, unknown>;
  is_demo: boolean;
}

export interface ShopperNoticeTemplate {
  title: string;
  banner: string;
  legal_review_required: boolean;
  notice_markdown: string;
}

export interface PromotionSuggestionItem {
  id: string;
  store_id: string;
  zone_id: string | null;
  zone_name: string | null;
  product_id: string | null;
  product_name: string | null;
  product_sku: string | null;
  rule_code: string;
  status: string;
  title: string;
  recommendation_text: string;
  window_start_utc: string;
  window_end_utc: string;
  sample_size_json: Record<string, unknown>;
  evidence_json: {
    observed_metrics?: Record<string, unknown>;
    thresholds?: Record<string, unknown>;
    explanation?: string;
    [key: string]: unknown;
  };
  comparison_disclaimer: string;
  decided_at_utc: string | null;
  decision_note: string | null;
  created_at_utc: string;
  is_demo: boolean;
}

export interface PromoGenerateResult {
  status: "ok" | "insufficient_data";
  reasons: string[];
  created_count: number;
  expired_count: number;
  suggestions: PromotionSuggestionItem[];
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

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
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
    if (resp.status === 401 && path !== "/api/v1/auth/login" && path !== "/api/v1/auth/me") {
      unauthorizedHandler?.();
    }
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
  listCamerasLiveStatus: () => requestJson<LiveCameraStatusItem[]>("/api/v1/cameras/live-status"),
  cameraLiveMjpegUrl: (cameraId: string, hud: boolean) =>
    `/api/v1/cameras/${cameraId}/live.mjpeg?hud=${hud ? "true" : "false"}`,
  cameraPreviewJpgUrl: (cameraId: string, hud: boolean) =>
    `/api/v1/cameras/${cameraId}/preview.jpg?hud=${hud ? "true" : "false"}`,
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

  listAlerts: (statusFilter?: string) =>
    requestJson<AlertItem[]>(
      statusFilter ? `/api/v1/alerts?status=${encodeURIComponent(statusFilter)}` : "/api/v1/alerts",
    ),
  listShelvesStatus: () => requestJson<ShelfStatusItem[]>("/api/v1/alerts/shelves"),
  patchAlert: (alertId: string, action: "acknowledge" | "resolve" | "false_alarm", note?: string) =>
    requestJson<AlertItem>(`/api/v1/alerts/${alertId}`, {
      method: "PATCH",
      body: JSON.stringify(note ? { action, note } : { action }),
    }),
  listShelfReferences: (zoneId: string) =>
    requestJson<ShelfReferenceItem[]>(`/api/v1/zones/${zoneId}/references`),
  uploadShelfReference: (zoneId: string, referenceType: "full" | "empty", file?: File) => {
    const fd = new FormData();
    fd.append("reference_type", referenceType);
    if (file) {
      fd.append("file", file);
    }
    return requestJson<ShelfReferenceItem>(`/api/v1/zones/${zoneId}/references`, {
      method: "POST",
      body: fd,
    });
  },

  analyticsOverview: (fromDate: string, toDate: string, granularity: "hour" | "day" | "month") =>
    requestJson<OverviewData>(
      `/api/v1/analytics/overview?from=${encodeURIComponent(fromDate)}&to=${encodeURIComponent(toDate)}&granularity=${granularity}`,
    ),
  analyticsZones: (fromDate: string, toDate: string) =>
    requestJson<ZoneSummaryRow[]>(
      `/api/v1/analytics/zones?from=${encodeURIComponent(fromDate)}&to=${encodeURIComponent(toDate)}`,
    ),
  analyticsHeatmap: (fromDate: string, toDate: string) =>
    requestJson<HeatmapData>(
      `/api/v1/analytics/heatmap?from=${encodeURIComponent(fromDate)}&to=${encodeURIComponent(toDate)}`,
    ),
  analyticsExportUrl: (dataset: "overview" | "zones" | "sales_comparison", fromDate: string, toDate: string) =>
    `/api/v1/analytics/export.csv?dataset=${dataset}&from=${encodeURIComponent(fromDate)}&to=${encodeURIComponent(toDate)}`,

  salesComparison: (fromDate: string, toDate: string) =>
    requestJson<SalesComparisonData>(
      `/api/v1/sales/comparison?from=${encodeURIComponent(fromDate)}&to=${encodeURIComponent(toDate)}`,
    ),
  listSalesImports: () => requestJson<SalesImportBatch[]>("/api/v1/sales/imports"),
  uploadSalesCsv: async (file: File, dryRun: boolean) => {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch(`/api/v1/sales/imports?dry_run=${dryRun ? "true" : "false"}`, {
      method: "POST",
      credentials: "include",
      body: fd,
    });
    const body = await resp.json().catch(() => ({}));
    if (resp.status === 401) {
      unauthorizedHandler?.();
    }
    return { status: resp.status, ok: resp.ok, body };
  },

  getSettings: () => requestJson<StoreSettings>("/api/v1/settings"),
  getShopperNotice: () => requestJson<ShopperNoticeTemplate>("/api/v1/settings/shopper-notice"),
  updateSettings: (payload: Partial<{
    name: string;
    timezone: string;
    event_retention_days: number;
    dwell_stop_sec: number;
    dwell_engaged_sec: number;
    save_blurred_alert_snapshots: boolean;
    open_hours_json: Record<string, unknown>;
  }>) =>
    requestJson<StoreSettings>("/api/v1/settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  listPromotions: (statusFilter?: string) =>
    requestJson<PromotionSuggestionItem[]>(
      statusFilter
        ? `/api/v1/promotions/suggestions?status=${encodeURIComponent(statusFilter)}`
        : "/api/v1/promotions/suggestions",
    ),
  generatePromotions: () =>
    requestJson<PromoGenerateResult>("/api/v1/promotions/suggestions/generate", {
      method: "POST",
    }),
  decidePromotion: (id: string, action: "approve" | "reject", decisionNote?: string) =>
    requestJson<PromotionSuggestionItem>(`/api/v1/promotions/suggestions/${id}`, {
      method: "PATCH",
      body: JSON.stringify(
        decisionNote ? { action, decision_note: decisionNote } : { action },
      ),
    }),
};
