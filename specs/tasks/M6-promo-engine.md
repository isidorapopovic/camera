# M6 — Explainable Promotion Suggestions Engine

**Tech Stack:** FastAPI, plain Python rules engine (no ML), PostgreSQL (`promotion_suggestion`, `hourly_*_metric`, `alert`, `sales_line`), React + TypeScript, `pytest`, `vitest`.
**Specs:** [AGENTS.md](../../AGENTS.md) · [GLOSSARY.md](../../GLOSSARY.md) · [00-product-brief.md](../00-product-brief.md) · [02-domain-and-schema.md](../02-domain-and-schema.md) · [04-analytics-and-promos.md](../04-analytics-and-promos.md)

## Global Constraints

- **Explainable rules in plain code only** — zero ML forecasting in MVP.
- **Nothing applies automatically:** Every suggestion starts `pending` and requires explicit `owner` approval or rejection.
- **Never suggest when data is insufficient:** Require `>= 14 days` lookback (`>= 28 days` for quiet hours) and `>= 70%` valid camera uptime during `store.open_hours_json`.
- **Mandatory comparison disclaimer** on every suggestion: *"Directional zone-level evidence only, not an individual conversion rate. Do not claim a promotion worked without a matched comparison period."*
- Rule 1 (`FREQUENT_STOCKOUT_NO_PROMO`) **suppresses** Rule 2 (`HIGH_DWELL_LOW_SALES`) for the same zone/SKU.

## Review Focus

1. **Insufficient data / low uptime:** A store with `10 days` of data or `55%` valid open-hour camera uptime must return **zero** suggestions with `status: "insufficient_data"` and explicit reason strings.
2. **Stockout suppression precedence:** A shelf with high dwell, low sales, **and** `>= 3` confirmed `shelf_empty` alerts in 14d must emit **only** `FREQUENT_STOCKOUT_NO_PROMO` ("restock earlier; do not promote"), never `HIGH_DWELL_LOW_SALES`.
3. **Closed hours polluting quiet-hour suggestions:** Hours outside `store.open_hours_json` must be excluded from `QUIET_HOURS_OFFER` and uptime denominators.
4. **RBAC on owner decisions:** `staff` users may view suggestions read-only (`GET`) but must receive `403` on `/generate` and `PATCH` approve/reject actions.
5. **Missing evidence metadata:** Every persisted `promotion_suggestion` must include non-empty `sample_size_json`, `evidence_json`, `window_start_utc`, `window_end_utc`, and `comparison_disclaimer`.

---

## 1. Goal & Scope

- **Goal:** Implement the deterministic, explainable promotion rules engine with minimum-data/uptime guards, stockout suppression precedence, full evidence/sample-size payloads, comparison-period disclaimers, and an owner approve/reject **Promotions** dashboard page.
- **Done-when:** Unit tests cover every threshold, guard, and suppression rule; running generation against the M1 Demo Mode seed produces all 3 expected rule suggestions with Rule 1 suppressing Rule 2; owner approve/reject updates DB state cleanly.

### In Scope
- `backend/src/backend/services/promo_engine.py` implementing all 3 rules (`FREQUENT_STOCKOUT_NO_PROMO`, `HIGH_DWELL_LOW_SALES`, `QUIET_HOURS_OFFER`) with thresholds read from `store.promo_config_json` (falling back to spec defaults).
- API: `GET /api/v1/promotions/suggestions`, `POST /api/v1/promotions/suggestions/generate`, `PATCH /api/v1/promotions/suggestions/{id}`.
- Frontend **Promotions** page with `PromotionEvidenceCard`, sample size, date range, disclaimer, and owner-only Approve/Reject controls.
- Integration test against Demo Mode seeded dataset.

### Out of Scope
- Automated POS pricing/promo execution, ML demand forecasting, vendor portal, post-promo causal lift claims (note disclaimer).

### Stub/Mock Disclosure Rule
- Clearly state in UI and docs that MVP generates recommendations only and **never** applies discounts automatically or claims promotional effectiveness without a comparison period.

## 2. Prerequisites

- **M5 human approval completed.**
- Working hourly aggregates (`hourly_store_metric`, `hourly_zone_metric`), `alert`, `sales_line`, `store.open_hours_json`, and M1 Demo Mode seed patterns.

## 3. Concrete File-by-File Tasks

### Task 1: Explainable Promotion Rules Engine
**Files:**
- Create: `backend/src/backend/services/promo_engine.py`
- Test: `backend/tests/test_promo_engine.py`

**Interfaces:**
- `generate_suggestions(session, store_id: UUID, as_of_utc: datetime | None = None) -> PromoGenerationResult`
  - Returns `{ status: "ok" | "insufficient_data", reasons: list[str], created: list[PromotionSuggestion], expired_count: int }`.
- Exact spec defaults (`specs/04-analytics-and-promos.md` §4):
  - Global guard: `min_days=14`, `min_uptime_pct=70.0`.
  - Rule 1 `FREQUENT_STOCKOUT_NO_PROMO`: `>= 3` confirmed `shelf_empty` alerts (excluding `false_alarm`) in 14d OR `empty_open_minutes / valid_open_minutes >= 0.15` (with `>= 10h` valid monitoring).
  - Rule 2 `HIGH_DWELL_LOW_SALES`: `stops_count >= 50` in 14d AND stops/engaged `>= 1.5x` store median AND `units_per_100_stops <= 0.5x` store/category median AND `>= 10` baseline sales units AND not suppressed by Rule 1.
  - Rule 3 `QUIET_HOURS_OFFER`: `>= 28d` history (`>= 4` matching weekdays per `(local_day_of_week, local_hour)` inside `open_hours_json`) AND mean visits `<= 0.5x` overall store open-hour mean AND bucket uptime `>= 70%`.
- Marks prior unactioned `pending` suggestions from older windows as `expired` when superseded.

- [x] **Step 1: Write failing tests** in `test_promo_engine.py`:
  - `test_returns_insufficient_data_under_14_days`
  - `test_returns_insufficient_data_under_70pct_uptime`
  - `test_rule1_frequent_stockout_excludes_false_alarms_and_suppresses_rule2`
  - `test_rule2_high_dwell_low_sales_builds_complete_evidence_json`
  - `test_rule3_quiet_hours_requires_28_days_and_ignores_closed_hours`
  - `test_every_suggestion_includes_sample_size_and_comparison_disclaimer`
- [x] **Step 2: Run tests to verify red** — `pytest backend/tests/test_promo_engine.py -v`.
- [x] **Step 3: Implement** `promo_engine.py` in plain, readable Python (no opaque scoring magic).
- [x] **Step 4: Run tests to verify green**.
- [x] **Step 5: Commit** — `cd33d45` (`feat(backend): implement explainable promotion rules engine`).

### Task 2: Promotions REST API & Owner Workflow
**Files:**
- Create: `backend/src/backend/api/v1/promotions.py`
- Modify: `backend/src/backend/main.py` (mount router)
- Test: `backend/tests/test_promotions_api.py`

**Interfaces:**
- `GET /api/v1/promotions/suggestions?status=` (`owner`/`staff`).
- `POST /api/v1/promotions/suggestions/generate` (`owner` only).
- `PATCH /api/v1/promotions/suggestions/{id}` with `{ "action": "approve" | "reject", "decision_note": "..." }` (`owner` only; rejects re-deciding non-`pending` rows with `409`).

- [x] **Step 1: Write failing tests**:
  - `test_staff_can_read_but_gets_403_on_generate_and_decide`
  - `test_owner_approve_and_reject_record_user_timestamp_and_note`
  - `test_deciding_already_approved_suggestion_returns_409`
  - `test_insufficient_data_returns_200_with_reasons_and_zero_created`
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `api/v1/promotions.py`.
- [x] **Step 4: Run tests to verify green**.
- [x] **Step 5: Commit** — `cd33d45` (bundled with Task 1 commit).

### Task 3: Frontend Promotions Page
**Files:**
- Create: `frontend/src/components/PromotionEvidenceCard.tsx`
- Create: `frontend/src/pages/PromotionsPage.tsx`
- Modify: `frontend/src/App.tsx` (replace placeholder route)
- Test: `frontend/src/pages/__tests__/PromotionsPage.test.tsx`

- [x] **Step 1: Write failing Vitest tests**:
  - `renders insufficient_data explanation clearly when no suggestions returned`
  - `displays evidence metrics, sample size, date window, and mandatory comparison disclaimer`
  - `Approve and Reject controls shown for owner and hidden/disabled for staff`
- [x] **Step 2: Run tests to verify red**.
- [x] **Step 3: Implement** `PromotionEvidenceCard.tsx` and `PromotionsPage.tsx` (with "Generate Suggestions" button, status filter tabs, note input, approve/reject actions).
- [x] **Step 4: Run tests & Vite build**.
- [x] **Step 5: Commit** — `1f47383` (`feat(frontend): build explainable Promotions review page`).

### Task 4: Demo Mode End-to-End Rule Integration Test
**Files:**
- Create: `tests/integration/test_m6_demo_promos.py`

- [x] **Step 1: Write integration test** running `demo_seed --days 60 --seed 42` → calling `POST /api/v1/promotions/suggestions/generate` → asserting all 3 `rule_code` values fire on the expected demo targets, Rule 1 suppresses Rule 2 on the stockout shelf, and every row has `is_demo = True` + non-empty `comparison_disclaimer`.
- [x] **Step 2: Run test** — `pytest tests/integration/test_m6_demo_promos.py -v`.
- [x] **Step 3: Commit** — `dca5fd2` (`test(integration): verify promotion engine end-to-end on demo seed`).

## 4. Automated & Manual Verification Commands (Definition of Done)

```powershell
# 1. Backend & integration tests
pytest backend/tests/test_promo_engine.py backend/tests/test_promotions_api.py tests/integration/test_m6_demo_promos.py -v

# 2. Frontend tests & build
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

**Manual Checks:**
- Open **Promotions** as `owner`, click **Generate Suggestions** on Demo Mode store, inspect evidence cards (sample size, metrics vs. thresholds, date window, disclaimer), approve one and reject one with a note, refresh page and confirm status persists.
- Open **Promotions** as `staff` and confirm read-only state.

## 5. Explicit Stop Gate

Before starting **M7 — Live RTSP, Privacy, Deployment & Pilot**:

- [x] Fresh outputs for pytest, vitest, Vite build, and demo generation test included.
- [x] Explicit statement confirming suggestions are rule-based, synthetic (`is_demo`) in Demo Mode, and never applied automatically.
- [x] Plain-English summary (≤5 lines) + 1–3 key code spots (`path:start-end`) shared for human review.
- [x] Exact local run commands provided.
- [x] **HARD STOP:** Wait for explicit human approval before starting M7. *(Approved 2026-12-29)*

### Observed Verification Results (2026-12-29)
- **`vision/tests`:** `56 passed in 6.11s`
- **`backend/tests` + `test_m2_zone_worker.py` + `test_m3_offline_recovery.py` + `test_m6_demo_promos.py`:** `77 passed, 12 warnings in 118.69s`
- **`frontend` tests (`vitest --run`):** `5` files, `18 passed` (`4.38s`)
- **`frontend` production build (`tsc -b && vite build`):** exit `0` — `dist/assets/index-1PMwW_gT.js 283.52 kB`, `dist/assets/index-Fwoc48xP.css 20.72 kB` (`703ms`)
- **Docker Compose live M6 probe (`http://localhost:5173`, `deploy-postgres-1` healthy, `deploy-backend-1` healthy, `deploy-frontend-1` started):**
  - `STAFF: LIST= 200 GEN= 403`, `STAFF_PATCH: 403`
  - `OWNER_GEN: 200 status= ok created= 3 expired= 0 codes= ['FREQUENT_STOCKOUT_NO_PROMO', 'HIGH_DWELL_LOW_SALES', 'QUIET_HOURS_OFFER']`
  - `Party Snacks Shelf` → `['FREQUENT_STOCKOUT_NO_PROMO']` (Rule 1 suppressed Rule 2); `Premium Coffee Shelf` → `HIGH_DWELL_LOW_SALES`; store quiet hours → `Quiet hours offer: Tuesday 14:00–16:00`; all rows `is_demo=True`, `has_disclaimer=True`
  - `OWNER_APPROVE: 200 status= approved`; `OWNER_REDECIDE: 409`; regenerated fresh pending batch (`REGEN_FOR_UI: 200 created= 3 expired= 2`)
  - Backend container logs clean (`GET /api/v1/health 200 OK`, zero errors, zero secrets)
