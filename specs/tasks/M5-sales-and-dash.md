# M5 — Sales CSV Import, Attention vs. Sales & Full Dashboard

**Tech Stack:** FastAPI, Python `csv`/`decimal`/`hashlib`, PostgreSQL (`AT TIME ZONE`), React + TypeScript, MIT/Apache-2.0 React charting library (verified in `LICENSES.md`), `pytest`, `vitest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [LICENSES.md](../../LICENSES.md) · [00-product-brief.md](../00-product-brief.md) · [01-architecture.md](../01-architecture.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

## Global Constraints

- Exact 9-column sales CSV contract: `timestamp, store_id, transaction_id, sku, product_name, category, quantity, unit_price, discount`.
- Store revenue sums `sales_line` directly — **never** through `zone_product` (prevents multi-zone SKU double-counting).
- **Mandatory disclaimer** on every API response, UI chart, and CSV export showing zone attention vs. sales: *"Zone-level attention vs. units sold — directional comparison only, not an individual conversion rate."*
- Display all timestamps and hour/day/month groupings in `store.timezone` (converted from UTC via `AT TIME ZONE`).
- Render `unknown` camera outage hours as explicit **unknown/gap** segments — never `0`.
- Verify and record the chosen frontend charting library in `LICENSES.md` (`MIT` / `Apache-2.0` / `BSD`) **before** installing.

## Review Focus

1. **UTF-8 BOM & naive timestamps on DST days:** Excel-exported UTF-8 BOM CSVs must parse cleanly; naive timestamps must interpret in `store.timezone` without shifting UTC dates incorrectly.
2. **Duplicate file vs. reordered rows vs. repeated POS line item:** Same file bytes → `409 Conflict` (`file_sha256`); reordered identical CSV → `0` new rows (`line_dedup_hash`); two genuinely identical scans in one `transaction_id` → both kept via `occurrence_index`.
3. **Multi-zone SKU revenue inflation:** A SKU linked to 2 shelf zones must count **once** in store totals and flag `"Shared SKU — also linked to 1 other zone"` on secondary comparison rows.
4. **Unknown outage plotted as zero:** Hours with `valid_camera_minutes = 0` must render a gap/hatched `Unknown` marker, never a dip to `0` visitors.
5. **CSV export formula/encoding safety:** Exported CSVs must escape leading `=`, `+`, `-`, `@` characters against spreadsheet formula injection and include the non-conversion disclaimer when exporting attention-vs-sales.

---

## 1. Goal & Scope

- **Goal:** Implement idempotent 9-column Sales CSV import with dry-run validation and row-level error reporting, timezone-aware hourly/daily/monthly analytics + zone attention-vs-sales join, Settings API, and all remaining dashboard pages (**Overview**, **Zones + heatmap**, **Sales**, **Settings**) with date filters and CSV export.
- **Done-when:** Importing a valid demo CSV succeeds, re-uploading triggers `409`, malformed rows return exact `line_number`/`column`/`code` errors, and all dashboard pages render accurately in `store.timezone` with working date filters, `unknown` gap markers, and CSV export.

### In Scope
- `POST /api/v1/sales/imports` (`?dry_run=true` + atomic commit default), `GET /api/v1/sales/imports`, `GET /api/v1/sales/comparison`.
- `GET /api/v1/analytics/{overview,zones,heatmap,export.csv}` backed by `hourly_store_metric` & `hourly_zone_metric`.
- `GET/PATCH /api/v1/settings` (`owner` writes: `timezone`, `event_retention_days`, `dwell_stop_sec`, `dwell_engaged_sec`, `open_hours_json`, `promo_config_json`).
- Shared React controls: `DateRangeFilter`, `StoreTimezoneBadge`, `UnknownGapOverlay`, `CsvExportButton`.
- Completed pages: **Overview**, **Zones (with heatmap)**, **Sales**, **Settings** (plus existing M2 **Cameras & Setup** and M4 **Shelves & Alerts**).

### Out of Scope
- Promotion rules engine & **Promotions** page (M6), RTSP backoff hardening & 30-day retention execution job (M7).

### Stub/Mock Disclosure Rule
- Clearly label Demo Mode data with the persistent banner; **Promotions** page remains explicitly labelled `"Coming in Milestone M6"`.

## 2. Prerequisites

- **M4 human approval completed.**
- Demo Mode seed data (`is_demo = true`) available for visual verification.
- **`LICENSES.md` entry verified** for chosen React charting library (e.g., `recharts` MIT or `echarts` Apache-2.0).

## 3. Concrete File-by-File Tasks

### Task 1: Sales CSV Validator, Deduplicator & Import API
**Files:**
- Create: `backend/src/backend/services/sales_import.py`
- Create: `backend/src/backend/api/v1/sales.py`
- Modify: `backend/src/backend/services/aggregates.py` (add `apply_sales_to_hourly`)
- Test: `backend/tests/test_sales_import.py`

**Interfaces:**
- `POST /api/v1/sales/imports?dry_run=false` (`owner` only, multipart CSV upload).
- Dry-run response: `{ row_count, valid_count, error_count, duplicate_count, errors: [{ line_number, column, code, message }] }`.
- Commit response: `201 Created` (atomic rollback + `422` if any row invalid; `409 Conflict` on duplicate `file_sha256`).
- `line_dedup_hash = sha256(f"{store_id}|{transaction_id}|{sku}|{quantity:.3f}|{unit_price:.2f}|{discount:.2f}|{occurrence_index}")`.

- [ ] **Step 1: Write failing tests** in `test_sales_import.py`:
  - `test_valid_csv_with_bom_imports_and_updates_hourly_sales`
  - `test_naive_timestamp_converted_using_store_timezone_including_dst`
  - `test_dry_run_reports_row_errors_without_writing_db`
  - `test_atomic_rollback_on_single_invalid_row`
  - `test_identical_file_sha256_returns_409`
  - `test_reordered_duplicate_rows_skipped_while_repeat_pos_scan_preserved`
  - `test_mismatched_store_id_and_negative_price_rejected`
  - `test_staff_gets_403_uploading_csv`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `sales_import.py` (using `Decimal` for all money/qty, server-computed `net_amount = (qty * unit_price) - discount`, product upsert on `(store_id, sku)`) and `api/v1/sales.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add idempotent 9-column sales CSV importer and validation"`

### Task 2: Analytics, Heatmap, Attention-vs-Sales & CSV Export API
**Files:**
- Create: `backend/src/backend/services/analytics_queries.py`
- Create: `backend/src/backend/api/v1/analytics.py`
- Modify: `backend/src/backend/api/v1/sales.py` (add `GET /api/v1/sales/comparison`)
- Test: `backend/tests/test_analytics_queries.py`

**Interfaces:**
- `GET /api/v1/analytics/overview?from=&to=&granularity=hour|day|month`
- `GET /api/v1/analytics/zones?from=&to=` (stops, engaged, avg dwell, `unknown_minutes`)
- `GET /api/v1/analytics/heatmap?from=&to=` (normalized zone centroids + intensity values + camera snapshot URL if available)
- `GET /api/v1/sales/comparison?from=&to=&zone_id=` (returns `units_per_100_stops` or `null` when `stops=0`/`unknown`, `shared_zone_count`, and mandatory `disclaimer` string)
- `GET /api/v1/analytics/export.csv?dataset=overview|zones|sales_comparison&from=&to=` (formula-injection escaped).

- [ ] **Step 1: Write failing tests**:
  - `test_overview_groups_by_store_timezone_day_not_utc`
  - `test_zero_valid_minutes_returns_is_unknown_true_not_zero`
  - `test_multi_zone_sku_never_inflates_store_total_and_flags_shared_badge`
  - `test_comparison_always_includes_non_conversion_disclaimer`
  - `test_csv_export_escapes_formula_prefixes`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** aggregate-backed SQL queries in `analytics_queries.py` (never scanning raw `visit_event`/`dwell_event` for dashboard charts).
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add timezone-aware analytics, heatmap, comparison, and CSV export APIs"`

### Task 3: Settings API
**Files:**
- Create: `backend/src/backend/api/v1/settings.py`
- Test: `backend/tests/test_settings_api.py`

**Interfaces:**
- `GET /api/v1/settings` (`owner`/`staff`), `PATCH /api/v1/settings` (`owner` only; validates IANA timezone via `zoneinfo.ZoneInfo`, `event_retention_days >= 1`, `dwell_engaged_sec >= dwell_stop_sec > 0`).

- [ ] **Step 1: Write failing tests** for invalid IANA timezone, `engaged < stop`, and `staff` `403`.
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** `api/v1/settings.py`.
- [ ] **Step 4: Run tests to verify green**.
- [ ] **Step 5: Commit** — `git commit -m "feat(backend): add store settings API with validation and RBAC"`

### Task 4: Frontend Chart Library & Shared Dashboard Controls
**Files:**
- Modify: `LICENSES.md` (approve charting lib)
- Modify: `frontend/package.json`
- Create: `frontend/src/components/DateRangeFilter.tsx`
- Create: `frontend/src/components/StoreTimezoneBadge.tsx`
- Create: `frontend/src/components/UnknownGapOverlay.tsx`
- Create: `frontend/src/components/CsvExportButton.tsx`

- [ ] **Step 1: Verify & record** chosen charting library licence (`MIT` / `Apache-2.0`) in `LICENSES.md` before `npm install`.
- [ ] **Step 2: Build** shared date-filter, timezone badge, unknown-gap chart indicator, and CSV export download button.
- [ ] **Step 3: Run `npm --prefix frontend run build`** (verify clean TypeScript compile).
- [ ] **Step 4: Commit** — `git commit -m "feat(frontend): add licensed chart library and shared dashboard controls"`

### Task 5: Complete Overview, Zones Heatmap, Sales & Settings Pages
**Files:**
- Create: `frontend/src/pages/OverviewPage.tsx`
- Create: `frontend/src/pages/ZonesHeatmapPage.tsx`
- Create: `frontend/src/pages/SalesPage.tsx`
- Create: `frontend/src/pages/SettingsPage.tsx`
- Modify: `frontend/src/App.tsx` (mount all 4 pages)
- Test: `frontend/src/pages/__tests__/DashboardPages.test.tsx`

- [ ] **Step 1: Write failing Vitest tests**:
  - `OverviewPage renders Unknown gap indicator instead of 0 for offline buckets`
  - `SalesPage renders mandatory non-conversion disclaimer and shows CSV row errors from dry-run`
  - `SettingsPage disables edit controls for staff role`
- [ ] **Step 2: Run tests to verify red**.
- [ ] **Step 3: Implement** all 4 pages with hour/day/month toggle, blurred-snapshot zone heatmap overlay, CSV drag/upload + dry-run preview + error table + import history, and Settings form.
- [ ] **Step 4: Run tests & Vite build**.
- [ ] **Step 5: Commit** — `git commit -m "feat(frontend): implement Overview, Zones heatmap, Sales, and Settings pages"`

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend tests
pytest backend/tests/test_sales_import.py backend/tests/test_analytics_queries.py backend/tests/test_settings_api.py -v

# 2. Frontend tests & production build
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

**Manual Checks:**
- Navigate all pages on seeded Demo Mode data: **Overview** (hour/day/month + date filter + CSV export), **Zones** (heatmap overlay + stops/engaged table), **Shelves & Alerts**, **Sales** (dry-run malformed CSV showing exact row error, import valid CSV, confirm re-upload `409`, confirm non-conversion disclaimer visible), **Cameras & Setup**, **Settings** (update `dwell_stop_sec`, confirm persistence).
- Confirm timezone badge matches `Europe/Belgrade` (or configured `store.timezone`) everywhere.

## 5. Explicit Stop Gate

Before starting **M6 — Promotion Suggestions**:

- [ ] Fresh outputs for pytest, vitest, Vite build, and sample CSV dry-run/import responses included.
- [ ] Explicit confirmation that **Promotions** page is still a placeholder stub (M6) and demo visuals use `is_demo = true`.
- [ ] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [ ] Exact local run commands provided.
- [ ] **HARD STOP:** Wait for explicit human approval before starting M6.
