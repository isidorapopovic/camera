# ShelfSense — Session Handoff (Milestone 6 Complete — Awaiting Approval Before M7)

> **Status:** **M0 (`220f300`), M1 (`6796004`), M2 (`9e5609a`), M3 (`f6b744f`), M4 (`4670ab3`), and M5 (`6fc0295`) are approved & merged into `main`. Milestone 6 (`M6-promo-engine.md`) is COMPLETE on branch `milestone/m6-promo-engine`**, paused at the **M6 Stop Gate** awaiting explicit human approval before starting **Milestone 7**.

---

## 1. Current State Snapshot

- **Git:**
  - `main`: includes merged M0–M5 (`6fc0295`).
  - Active branch: **`milestone/m6-promo-engine`** (commits: `cd33d45` Tasks 1–2, `1f47383` Task 3, `dca5fd2` Task 4, plus M6 docs/handoff commit).
- **Completed in M6:**
  - **Explainable Promotion Rules Engine (`cd33d45`):** `backend/src/backend/services/promo_engine.py` implementing plain-code `FREQUENT_STOCKOUT_NO_PROMO` (highest precedence, excludes `false_alarm`, suppresses `HIGH_DWELL_LOW_SALES` for the same zone), `HIGH_DWELL_LOW_SALES`, and `QUIET_HOURS_OFFER` (`>= 28d` history, excludes closed hours and `store.open_hours_json.closed_dates`). Adjusts `effective_min_days = max(1, min_days - closed_in_14d)` so holiday closures (e.g. `2026-12-25` inside a 14d window on `2026-12-29`) do not falsely return `insufficient_data`.
  - **Promotions REST API (`cd33d45`):** `backend/src/backend/api/v1/promotions.py` & `schemas/promotions.py`, mounted in `main.py`: `GET /api/v1/promotions/suggestions` (`owner`/`staff`), `POST /api/v1/promotions/suggestions/generate` (`owner` only, returns `200` with `insufficient_data` + reasons if below guards), `PATCH /api/v1/promotions/suggestions/{id}` (`owner` only, `409` on re-deciding non-`pending` rows, store-scoped).
  - **Frontend Promotions Page (`1f47383`):** `PromotionEvidenceCard.tsx`, `PromotionsPage.tsx`, `PromotionsPage.test.tsx`, `api/client.ts`, `App.tsx` (replaced placeholder route), `styles/tokens.css`. Shows rule badge, status, date window in store timezone, sample size, observed metrics vs thresholds, mandatory comparison disclaimer, and owner-only Approve/Reject controls with optional note.
  - **Demo Seed Integration Test (`dca5fd2`):** `tests/integration/test_m6_demo_promos.py` verifying all 3 `rule_code` values fire on the 60-day `demo_seed`, Rule 1 suppresses Rule 2 on `Party Snacks Shelf`, Rule 2 targets `Premium Coffee Shelf`, Rule 3 targets Tuesday `14:00`, all rows carry `is_demo=True` + disclaimer, and approve/reject persistence + `409` conflict guard work end-to-end.

---

## 2. Fresh Verification Evidence (2026-12-29)

- **`vision/tests`:** `56 passed in 6.11s`
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py` + `test_m6_demo_promos.py`:** `77 passed, 12 warnings in 118.69s`
- **`frontend` tests (`vitest --run`):** `5` test files, `18 passed` (`4.38s`)
- **`frontend` production build (`tsc -b && vite build`):** exit `0` — `dist/assets/index-1PMwW_gT.js 283.52 kB`, `dist/assets/index-Fwoc48xP.css 20.72 kB` (`703ms`)
- **Docker Compose (`deploy-postgres-1` healthy, `deploy-backend-1` healthy, `deploy-frontend-1` started):**
  - `STAFF: LIST= 200 GEN= 403`, `STAFF_PATCH: 403`
  - `OWNER_GEN: 200 status= ok created= 3 expired= 0 codes= ['FREQUENT_STOCKOUT_NO_PROMO', 'HIGH_DWELL_LOW_SALES', 'QUIET_HOURS_OFFER']`
  - `ASSERTIONS: party= ['FREQUENT_STOCKOUT_NO_PROMO'] coffee= ['HIGH_DWELL_LOW_SALES'] quiet= ['Quiet hours offer: Tuesday 14:00–16:00']`
  - `OWNER_APPROVE: 200 status= approved`, `OWNER_REDECIDE: 409`, `REGEN_FOR_UI: 200 created= 3 expired= 2`, `FRONTEND_ROOT: 200`, `LIVE_M6_PROBE_OK=True`
  - Backend container logs clean (`GET /api/v1/health 200 OK`, zero errors, zero secrets).

---

## 3. Running Stack & Verified Commands

- **UI:** `http://localhost:5173` (Demo `owner`: `owner@demo.shelfsense.local`, Demo `staff`: `staff@demo.shelfsense.local`, passwords in local gitignored `.env`).

```powershell
# Start / rebuild stack
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build

# Test suites
.\.venv\Scripts\pytest.exe vision/tests -v
.\.venv\Scripts\pytest.exe backend/tests tests/integration/test_m2_zone_worker.py tests/integration/test_m3_offline_recovery.py tests/integration/test_m6_demo_promos.py -v
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## 4. Known Stubs, Limitations & Unbuilt Milestones

- **Rule-based recommendations only:** MVP promotion suggestions are deterministic plain-code rules (zero ML), never applied automatically, and never claim post-promo effectiveness without a matched comparison period.
- **Demo Mode:** Current UI displays clearly watermarked synthetic `is_demo = true` data (`60`-day seeded dataset).
- **Real-store accuracy:** `UNMEASURED — pending consented local retail footage`.
- **Detector hooks (M2/M4):** `_get_snapshot_detector()` and `_get_reference_detector()` default to `None` until wired to lazy ONNX loading on real footage.
- **Unbuilt milestone:** **M7** (`specs/tasks/M7-rtsp-privacy-pilot.md`) — live RTSP exponential backoff reconnect, configurable 30-day retention cleanup job, ONNX Runtime benchmark comparison, shopper privacy notice template, README, and store pilot preflight checklist.

---

## 5. Exact Prompt to Start Milestone 7 Cleanly (After Approving M6)

```text
M6 approved. Merge `milestone/m6-promo-engine` cleanly (`--no-ff`) into `main`, branch `milestone/m7-rtsp-privacy-pilot`, and execute **Milestone 7 (`specs/tasks/M7-rtsp-privacy-pilot.md`)** using `finishing-a-development-branch`, `executing-plans`, `test-driven-development`, and `verification-before-completion`.

Read `SESSION_HANDOFF.md`, `AGENTS.md`, `LICENSES.md`, `specs/00-product-brief.md`, `specs/01-architecture.md`, `specs/03-vision-interfaces.md`, and `specs/tasks/M7-rtsp-privacy-pilot.md`.

Key locked notes:
- Live RTSP client with bounded frame-dropping queue, exponential backoff reconnect, and env-var credential resolution only (no secrets logged or echoed).
- Configurable retention cleanup job (default 30 days for detailed events + blurred snapshots/alert crops; preserve hourly aggregates).
- Honest ONNX Runtime CPU benchmark (record exact measured FPS, latency, RAM; keep real-store accuracy marked UNMEASURED pending consented local footage).
- Shopper privacy notice template (flagged as requiring legal review before live store use), complete README, and store pilot preflight checklist.
- Follow strict RED -> GREEN TDD, run full suites + Docker verification, update `M7-rtsp-privacy-pilot.md` and `SESSION_HANDOFF.md`, and HARD STOP at the M7 Stop Gate.
```
