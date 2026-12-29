# M5 — Sales CSV Import, Attention vs. Sales & Full Dashboard

**Tech Stack:** FastAPI, Python `csv`/`decimal`/`hashlib`, PostgreSQL (`AT TIME ZONE` / `ZoneInfo`), React + TypeScript, zero-dependency responsive SVG charts (recorded in `LICENSES.md`), `pytest`, `vitest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

## Global Constraints

- Exact 9-column sales CSV contract: `timestamp, store_id, transaction_id, sku, product_name, category, quantity, unit_price, discount`.
- Store revenue sums `sales_line` directly — **never** through `zone_product` (prevents multi-zone SKU double-counting).
- **Mandatory disclaimer** on every API response, UI chart, and CSV export showing zone attention vs. sales: *"Zone-level attention vs. units sold — directional comparison only, not an individual conversion rate."*
- Display all timestamps and hour/day/month groupings in `store.timezone` (converted from UTC).
- Render `unknown` camera outage hours as explicit **unknown/gap** segments — never `0`.
- Verify and record the chosen frontend charting approach in `LICENSES.md` (`MIT (in-repo)`) **before** shipping.

## Review Focus

1. **UTF-8 BOM & naive timestamps on DST days:** Excel-exported UTF-8 BOM CSVs parse cleanly; naive timestamps interpret in `store.timezone` without shifting UTC dates incorrectly.
2. **Duplicate file vs. reordered rows vs. repeated POS line item:** Same file bytes → `409 Conflict` (`file_sha256`); reordered identical CSV → `0` new rows (`line_dedup_hash`); two genuinely identical scans in one `transaction_id` → both kept via `occurrence_index`.
3. **Multi-zone SKU revenue inflation:** A SKU linked to 2 shelf zones counts **once** in store totals and flags `"Shared SKU — also linked to N other zone(s)"` / `"Secondary placement"` on comparison rows.
4. **Unknown outage plotted as zero:** Hours/days with `valid_camera_minutes = 0` render a hatched slate `Unknown` marker, never a dip to `0` visitors.
5. **CSV export formula/encoding safety:** Exported CSVs escape leading `=`, `+`, `@`, `\t`, `\r`, and non-numeric `-` against spreadsheet formula injection and include the non-conversion disclaimer when exporting attention-vs-sales.

---

## 1. Goal & Scope

- **Goal:** Implement idempotent 9-column Sales CSV import with dry-run validation and row-level error reporting, timezone-aware hourly/daily/monthly analytics + zone attention-vs-sales join, Settings API, and all remaining dashboard pages (**Overview**, **Zones + heatmap**, **Sales**, **Settings**) with date filters and CSV export.
- **Done-when:** Importing a valid demo CSV succeeds, re-uploading triggers `409`, malformed rows return exact `line_number`/`column`/`code` errors, and all dashboard pages render accurately in `store.timezone` with working date filters, `unknown` gap markers, and CSV export.

### In Scope
- `POST /api/v1/sales/imports` (`?dry_run=true` + atomic commit default), `GET /api/v1/sales/imports`, `GET /api/v1/sales/comparison`.
- `GET /api/v1/analytics/{overview,zones,heatmap,export.csv}` backed by `hourly_store_metric` & `hourly_zone_metric`.
- `GET/PATCH /api/v1/settings` (`owner` writes: `name`, `timezone`, `event_retention_days`, `dwell_stop_sec`, `dwell_engaged_sec`, `save_blurred_alert_snapshots`, `open_hours_json`, `promo_config_json`).
- Shared React controls: `DateRangeFilter`, `StoreTimezoneBadge`, `UnknownGapOverlay`, `CsvExportButton`, `TrendChart`.
- Completed pages: **Overview**, **Zones (with heatmap)**, **Sales**, **Settings** (plus existing M2 **Cameras & Setup** and M4 **Shelves & Alerts**).

### Out of Scope
- Promotion rules engine & **Promotions** page (M6), RTSP backoff hardening & 30-day retention execution job (M7).

### Stub/Mock Disclosure Rule
- Clearly label Demo Mode data with the persistent banner; **Promotions** page remains explicitly labelled `"Coming in Milestone M6"`.

## 2. Prerequisites

- **M4 human approval completed (`4670ab3` on `main`).**
- Demo Mode seed data (`is_demo = true`) available for verification.
- **`LICENSES.md` entry verified** for built-in zero-dependency SVG charts (`MIT (in-repo)`).

## 3. Concrete File-by-File Tasks

### Task 1: Sales CSV Validator, Deduplicator & Import API
**Files:**
- Modify: `backend/src/backend/services/aggregates.py` (`apply_sales_to_hourly`)
- Create: `backend/src/backend/schemas/sales.py`
- Create: `backend/src/backend/services/sales_import.py`
- Create: `backend/src/backend/api/v1/sales.py`
- Test: `backend/tests/test_sales_import.py`

- [x] **Step 1: Write failing tests** (BOM + negative return qty, naive DST timestamps, dry-run without writes, atomic rollback on invalid row, duplicate `file_sha256` `409`, reordered rows dedup + repeat POS scan via `occurrence_index`, mismatched store/negative price, `staff` `403`).
- [x] **Step 2: Run tests to verify red** (`8 failed` 404).
- [x] **Step 3: Implement** `sales_import.py` (using `Decimal`, server-computed `net_amount`, product upsert, `ON CONFLICT DO NOTHING RETURNING id`) and `api/v1/sales.py`.
- [x] **Step 4: Run tests to verify green** (`8 passed in 9.05s`).
- [x] **Step 5: Commit** — `30a43e0` (`feat(backend): add idempotent 9-column sales CSV importer and validation`).

### Task 2: Analytics, Heatmap, Attention-vs-Sales & CSV Export API
**Files:**
- Create: `backend/src/backend/schemas/analytics.py`
- Create: `backend/src/backend/services/analytics_queries.py`
- Create: `backend/src/backend/api/v1/analytics.py`
- Modify: `backend/src/backend/api/v1/sales.py` (`GET /api/v1/sales/comparison`)
- Test: `backend/tests/test_analytics_queries.py`

- [x] **Step 1: Write failing tests** (store-timezone day grouping, `is_unknown` never 0, multi-zone SKU primary attribution + shared badge without inflating store total, mandatory non-conversion disclaimer, CSV export formula-prefix escaping).
- [x] **Step 2: Run tests to verify red** (`4 failed`).
- [x] **Step 3: Implement** aggregate-backed SQL queries in `analytics_queries.py` and `/api/v1/analytics/*` routes.
- [x] **Step 4: Run tests to verify green** (`7 passed in 7.53s` with `test_settings_api.py`).
- [x] **Step 5: Commit** — `52a5809` (`feat(backend): add timezone-aware analytics, heatmap, comparison, and CSV export APIs`).

### Task 3: Settings API
**Files:**
- Create: `backend/src/backend/api/v1/settings.py`
- Test: `backend/tests/test_settings_api.py`

- [x] **Step 1: Write failing tests** (owner read/update persisted, invalid IANA timezone / `engaged < stop` / invalid `closed_dates` `422`, `staff` read `200` / patch `403`).
- [x] **Step 2: Run tests to verify red** (`3 failed`).
- [x] **Step 3: Implement** `api/v1/settings.py`.
- [x] **Step 4: Run tests to verify green** (`7 passed in 7.53s` with `test_analytics_queries.py`).
- [x] **Step 5: Commit** — `9f4cbb6` (`feat(backend): add store settings API with validation and RBAC`).

### Task 4: Frontend Chart Library & Shared Dashboard Controls
**Files:**
- Modify: `LICENSES.md` (`Built-in SVG charts (in-repo React + TS)` — `MIT (in-repo)`)
- Modify: `frontend/src/api/client.ts`
- Create: `DateRangeFilter.tsx`, `StoreTimezoneBadge.tsx`, `UnknownGapOverlay.tsx`, `CsvExportButton.tsx`, `TrendChart.tsx`

- [x] **Step 1: Record** zero-dependency built-in SVG charting decision in `LICENSES.md`.
- [x] **Step 2: Build** shared date-filter, timezone badge, unknown-gap chart indicator, CSV export button, and hatched-unknown SVG `TrendChart`.
- [x] **Step 3: Verify clean TypeScript compile** (verified in `vite build` below).
- [x] **Step 4: Commit** — `daec70b` (`feat(frontend): add zero-dep SVG trend chart and shared dashboard controls`).

### Task 5: Complete Overview, Zones Heatmap, Sales & Settings Pages
**Files:**
- Create: `OverviewPage.tsx`, `ZonesHeatmapPage.tsx`, `SalesPage.tsx`, `SettingsPage.tsx`
- Modify: `frontend/src/App.tsx`, `frontend/src/__tests__/AuthShell.test.tsx`, `frontend/src/styles/tokens.css`
- Test: `frontend/src/pages/__tests__/DashboardPages.test.tsx`

- [x] **Step 1: Write failing Vitest tests** (`OverviewPage` Unknown gap, `ZonesHeatmapPage` polygons, `SalesPage` disclaimer + dry-run row errors, `SettingsPage` staff read-only).
- [x] **Step 2: Run tests to verify red** (`Failed to resolve import "../OverviewPage"`).
- [x] **Step 3: Implement** all 4 pages and mount in `App.tsx` (**Promotions** stays M6 placeholder).
- [x] **Step 4: Run tests & Vite build** (`15 passed in 4.16s`; `vite build` → `278.14 kB` in `820ms`).
- [x] **Step 5: Commit** — `ef661ab` (`feat(frontend): implement Overview, Zones heatmap, Sales, and Settings pages`).

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend & vision tests
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py -v

# 2. Frontend tests & production build
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

## 5. Explicit Stop Gate

Before starting **M6 — Promotion Suggestions**:

- [x] Fresh outputs for pytest, vitest, Vite build, and live 60-day demo + CSV dry-run/upload/409 probe recorded below.
- [x] Explicit confirmation that **Promotions** page is still a placeholder stub (M6) and demo visuals use `is_demo = true`.
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [x] **HARD STOP:** Wait for explicit human approval before starting M6.

## 6. Observed Verification Results (2026-12-29)

- **`vision/tests`:** `56 passed in 6.65s`.
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `68 passed, 10 warnings in 101.56s` against PostgreSQL 16.
- **`frontend` tests & build:** `15 passed` (`4.16s`); `vite build` → `dist/assets/index-BurNF_TM.js 278.14 kB`, `index-DM-3-AYJ.css 18.55 kB` (`820ms`).
- **Docker Compose rebuild & live 60-day Demo + CSV probe (`http://localhost:5173`):**
  - `OVERVIEW_DAY: 200 points= 61 visits= 29352 net= 46623.40`
  - `ZONES: 200 count= 6`
  - `HEATMAP: 200 max_stops= 15029 cams= 2`
  - `COMPARISON: 200 disclaimer_ok= True rows= 6`
  - `EXPORT_CSV: 200 disclaimer_ok= True bytes= 705`
  - `SETTINGS: 200 tz= Europe/Belgrade retention= 30`
  - `DRY_RUN_BAD: 200 errors= 1 code= INVALID_PRICE`
  - `UPLOAD_1: 201 imported= 2` (includes return row `quantity = -1`)
  - `UPLOAD_2_DUP: 409`
  - `PROBE_CLEANUP_OK=True` (cleaned up synthetic probe batch/tx/line & hourly delta).
- **Still unbuilt:** **Promotions** rules engine & page (**M6**); live RTSP reconnect, 30-day retention purge job, ONNX Runtime benchmark & Caddy TLS / pilot checklist (**M7**).
