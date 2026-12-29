# ShelfSense — Session Handoff (Milestone 5 Complete — Awaiting Approval Before M6)

> **Status:** **M0 (`220f300`), M1 (`6796004`), M2 (`9e5609a`), M3 (`f6b744f`), and M4 (`4670ab3`) are approved & merged into `main`. Milestone 5 (`M5-sales-and-dash.md`) is COMPLETE on branch `milestone/m5-sales-and-dash`**, paused at the **M5 Stop Gate** awaiting explicit human approval before starting **Milestone 6**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0–M4 (`4670ab3`).
  - Active branch: **`milestone/m5-sales-and-dash`**.
- **Completed in M5:**
  - **Idempotent 9-Column Sales CSV Importer (`30a43e0`):** `POST /api/v1/sales/imports` (`?dry_run=true` + atomic commit default), `GET /api/v1/sales/imports`, UTF-8 BOM support, DST-safe naive timestamp conversion in `store.timezone`, negative `quantity` returns accepted, `file_sha256` batch dedup (`409`), `line_dedup_hash` with `occurrence_index`, product/tx upserts, and `apply_sales_to_hourly` strictly for new lines.
  - **Timezone-Aware Analytics, Heatmap, Comparison & Export APIs (`52a5809`):** `GET /api/v1/analytics/{overview,zones,heatmap,export.csv}` + `GET /api/v1/sales/comparison`. Aggregate-backed (never scans raw event tables), `is_unknown` never plotted as `0`, store totals sum `sales_line` directly, primary-zone SKU attribution with shared-SKU badges, mandatory non-conversion disclaimer, and spreadsheet formula-injection escaping on CSV exports.
  - **Settings API (`9f4cbb6`):** `GET/PATCH /api/v1/settings` (`owner` writes / `staff` read-only) validating IANA timezone (`ZoneInfo`), `event_retention_days`, `dwell_engaged_sec >= dwell_stop_sec > 0`, `save_blurred_alert_snapshots`, and `open_hours_json.closed_dates` (`YYYY-MM-DD`).
  - **Zero-Dep SVG Charts & Shared Controls (`daec70b`):** Recorded `Built-in SVG charts (in-repo React + TS)` (`MIT (in-repo)`) in `LICENSES.md`. Added `DateRangeFilter`, `StoreTimezoneBadge`, `UnknownGapOverlay`, `CsvExportButton`, and hatched-unknown `TrendChart`.
  - **Dashboard Pages (`ef661ab`):** Mounted **Overview**, **Zones and heatmap**, **Sales and attention**, and **Settings** in `App.tsx` (alongside M2 **Cameras and setup** and M4 **Shelves and alerts**). Only **Promotions** remains an explicit `"Coming in Milestone M6"` placeholder.

---

## 2. Fresh Verification Evidence (2026-12-29)

- **`vision/tests`:** `56 passed in 6.65s`
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py`:** `68 passed, 10 warnings in 101.56s`
- **`frontend` tests & build:** `15 passed` (`4.16s`); `vite build` → `dist/assets/index-BurNF_TM.js 278.14 kB`, `index-DM-3-AYJ.css 18.55 kB` (`820ms`)
- **Docker Compose (`deploy-postgres-1`, `deploy-backend-1`, `deploy-frontend-1` rebuilt & running):**
  - `OVERVIEW_DAY: 200 points= 61 visits= 29352 net= 46623.40`
  - `ZONES: 200 count= 6`, `HEATMAP: 200 max_stops= 15029 cams= 2`
  - `COMPARISON: 200 disclaimer_ok= True rows= 6`, `EXPORT_CSV: 200 disclaimer_ok= True bytes= 705`
  - `SETTINGS: 200 tz= Europe/Belgrade retention= 30`
  - `DRY_RUN_BAD: 200 errors= 1 code= INVALID_PRICE`, `UPLOAD_1: 201 imported= 2`, `UPLOAD_2_DUP: 409`, `PROBE_CLEANUP_OK=True`

---

## 3. Running Stack & Verified Commands

- **UI:** `http://localhost:5173` (Demo `owner`: `owner@demo.shelfsense.local`, Demo `staff`: `staff@demo.shelfsense.local`, passwords in local gitignored `.env`).

```powershell
# Start stack
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build

# Test suites
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py -v
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## 4. Known Stubs, Limitations & Unbuilt Milestones

- **Demo Mode:** Current UI displays clearly watermarked synthetic `is_demo = true` data (`60`-day seeded dataset).
- **Promotions placeholder:** **Promotions** tab intentionally displays `"Coming in Milestone M6"` until the explainable rules engine ships.
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage`.
- **Detector hooks (M2/M4):** `_get_snapshot_detector()` and `_get_reference_detector()` default to `None` until wired to lazy ONNX loading on real footage.
- **Unbuilt milestones:** Explainable promotion rules engine & **Promotions** page (**M6**); live RTSP exponential backoff, 30-day retention cleanup job, ONNX Runtime benchmark, shopper privacy notice, README & store pilot checklist (**M7**).

---

## 5. Exact Prompt to Start Milestone 6 Cleanly (After Approving M5)

```text
M5 approved. Merge `milestone/m5-sales-and-dash` cleanly (`--no-ff`) into `main`, branch `milestone/m6-promo-engine`, and execute **Milestone 6 (`specs/tasks/M6-promo-engine.md`)** using `finishing-a-development-branch`, `executing-plans`, `test-driven-development`, `frontend-design`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `LICENSES.md`, `specs/02-domain-and-schema.md`, `specs/04-analytics-and-promos.md`, and `specs/tasks/M6-promo-engine.md`.

Key locked notes:
- Global guards: >= 14d history (28d for quiet hours), >= 70% valid camera uptime during open hours (excluding `store.open_hours_json.closed_dates`).
- Precedence: `FREQUENT_STOCKOUT_NO_PROMO` suppresses `HIGH_DWELL_LOW_SALES` for the same zone/SKU.
- Owner-only approve/reject workflow with mandatory `sample_size_json`, `evidence_json`, and `comparison_disclaimer` — nothing applied automatically.
- Follow strict RED -> GREEN TDD, run full suites + Docker verification on 60-day demo data, update `M6-promo-engine.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M6 Stop Gate.
```
