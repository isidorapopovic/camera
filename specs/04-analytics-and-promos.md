# 04 — Analytics Math, Shelf v1 Logic, Sales Import & Promotion Rules

This document specifies the deterministic algorithms, state machines, validation rules, and explainable promotion logic implemented across `/vision` and `/backend`.

## 1. Geometry Math & Tracking State Machines

All geometry operates in normalized `[0.0, 1.0]` coordinates matching `zone.polygon_norm`.

### 1.1 Floor Position Projection

Each tracked person bounding box $(x_1, y_1, x_2, y_2)$ maps to its **bottom-center floor point**:

$$P = \left(\text{clamp}\!\left(\frac{x_1 + x_2}{2},\, 0,\, 1\right),\ \text{clamp}(y_2,\, 0,\, 1)\right)$$

Rationale: overhead and angled retail cameras introduce parallax on heads and torsos; the bottom-center approximates where feet touch the floor plane.

### 1.2 Directed Entrance Line Crossing with Debounce

An `entrance_line` zone defines segment $A \to B$ and a stored unit inward normal vector $\hat{n} = (n_x, n_y)$ (configured in the setup UI as an arrow pointing into the store).

Given consecutive floor points $P_{t-1}$ and $P_t$ for one track:

1. **Segment intersection test** using 2D cross products ($u \times v = u_x v_y - u_y v_x$):
   - $d_1 = (B - A) \times (P_{t-1} - A)$
   - $d_2 = (B - A) \times (P_t - A)$
   - $d_3 = (P_t - P_{t-1}) \times (A - P_{t-1})$
   - $d_4 = (P_t - P_{t-1}) \times (B - P_{t-1})$
   - Segments intersect when $(d_1 \cdot d_2 \le 0)$ and $(d_3 \cdot d_4 \le 0)$ and strictly not both endpoints collinear without sign change.
2. **Minimum displacement guard:** Require $\|P_t - P_{t-1}\| \ge \text{min\_cross\_distance\_norm}$ (default `0.02`) across the crossing or buffered short trajectory window (`last_stable_point` before jitter) to suppress box-wobble noise sitting on the line.
3. **Direction classification:**
   - $s = (P_t - P_{t-1}) \cdot \hat{n}$
   - $s > 0 \implies$ `inward` (increments visitor count).
   - $s < 0 \implies$ `outward`.
   - $s = 0 \implies$ ignore (parallel slide along the line).
4. **Debounce window:** Track per-`(zone_id, track_session_id)` `last_crossing_ts`. Ignore any subsequent crossing within `entrance_debounce_sec` (default `3.0s`).

### 1.3 Zone Membership & Track-Loss Stitching (Dwell)

- **Membership:** Standard even-odd ray-casting point-in-polygon check against `zone.polygon_norm` using floor point $P_t$. Optional small exit hysteresis (`exit_grace_frames = 2`) avoids splitting a dwell when a box momentarily jitters across a polygon edge.
- **Data structure:** Maintain per-zone `DwellSession`:
  - `dwell_session_id` (UUID)
  - `current_track_id` (int)
  - `track_session_id` (UUID — preserves the initial random session ID across stitches)
  - `entered_at_ts`, `last_seen_ts`, `last_floor_point`
  - `state`: `active` | `pending_stitch`
  - `stitched_segments`: `int` (starts at `1`)
- **Transition rules:**
  1. Track inside zone with no active session → first check `pending_stitch` sessions in the **same zone** satisfying:
     - `frame_ts - session.last_seen_ts <= stitch_window_sec` (default `2.5s`, locked conservative bound)
     - Euclidean distance $\|P_t - \text{session.last\_floor\_point}\| \le \text{stitch\_radius\_norm}$ (default `0.06`, locked conservative bound)
     - Select the **nearest unmatched** `pending_stitch` session (one-to-one greedy assignment sorted by distance).
     - **Match found:** resume session (`state = active`, `current_track_id = track.track_id`, `stitched_segments += 1`). Do not emit a second stop.
     - **No match:** start a new `DwellSession`.
  2. Active session's `track_id` disappears or leaves polygon → transition to `pending_stitch` (record `last_seen_ts`, `last_floor_point`).
  3. `pending_stitch` session expires (`frame_ts - last_seen_ts > stitch_window_sec`) or EOF reached → **finalize** and emit `dwell_event`:
     - `duration_sec = last_seen_ts - entered_at_ts` (excludes dead time after disappearance).
     - Clamp/flag anomalies where `duration_sec > max_dwell_sec` (default `1800s`, e.g., mannequin or coat rack false positive) — emit diagnostic warning and exclude from promo medians.
     - `is_stop = (duration_sec >= store.dwell_stop_sec)` (default `3.0s`).
     - `is_engaged = (duration_sec >= store.dwell_engaged_sec)` (default `15.0s`).

## 2. Shelf v1 Logic & Alert Hysteresis

### 2.1 Pre-Check Gates (Always Return `UNKNOWN` — Never `0` or `EMPTY`)

Evaluate in exact order; stop at the first failing gate:

1. **Camera offline / stale frame:** Connection lost past `offline_grace_sec` (default `15s`) or frame timestamp gap exceeds timeout → `ShelfState.UNKNOWN`, `UnknownReason.CAMERA_OFFLINE`.
2. **Missing reference:** Either `full_image_bgr` or `empty_image_bgr` is missing → `UNKNOWN`, `MISSING_REFERENCE`.
3. **Image quality gate (poor image):**
   - Mean grayscale luminance `< 20` (too dark) or `> 235` (blown out).
   - Variance of Laplacian on frame `< 40.0` (severe defocus/smudge/blur).
   - Failing either → `UNKNOWN`, `POOR_IMAGE`.
4. **Person-box occlusion guard:**
   - Expand every detected person box in the frame by `occlusion_margin_norm` (default `0.02`) on all four sides, clamped to `[0, 1]`.
   - Compute intersection area between union of expanded person boxes and the shelf polygon bounding mask.
   - If `occluded_area / shelf_area > max_occlusion_ratio` (default `0.05`; configurable down to `0.00` for strict zero-overlap) → `UNKNOWN`, `OCCLUDED_BY_PERSON`.
   - **Important:** For brief occlusion (`<= max_occlusion_freeze_sec`, default `600s`), do **not** increment or reset hysteresis counters. If continuous occlusion exceeds `max_occlusion_freeze_sec` (`600s`), transition to `UNKNOWN`, **reset** pending open/close hysteresis counters, and emit a `camera_degraded` warning.
5. **Reference alignment & moved-camera check:**
   - Extract ORB (or AKAZE) keypoints + descriptors on the **static background context outside the shelf ROI** (so restocking products doesn't destroy matches).
   - Match against the `full` reference using `BFMatcher` + Lowe's ratio test (`0.75`), then estimate homography $H$ with RANSAC (`reproj_threshold = 4.0 px`).
   - If `inliers < min_homography_inliers` (default `15`) OR normalized corner warp shift exceeds `max_camera_shift_norm` (default `0.05`) → `UNKNOWN`, `CAMERA_MOVED` (raises `camera_degraded` warning; prompts owner to re-align or recapture reference).
   - Otherwise, warp the current frame into the reference coordinate space before cropping the shelf polygon.

### 2.2 Shelf v1 Scoring (Replaceable behind `ShelfChecker`)

1. Mask the aligned crop strictly to the shelf polygon and apply **CLAHE on the L-channel in Lab color space** to reduce lighting drift.
2. Split the shelf ROI bounding box into a configurable sub-grid (default `4 × 2` patches; ignore patches outside the polygon).
3. For each valid patch, compute a normalized similarity vector against both `full` and `empty` references:
   - Structural similarity (SSIM, `w_ssim = 0.45`)
   - Hue/Saturation histogram correlation (`w_hist = 0.30`)
   - Canny edge-density ratio (`w_edge = 0.25`)
4. Compute relative fullness score $s \in [0, 1]$:
   $$s = \text{clamp}\!\left(\frac{\text{sim}(c, \text{full}) - \text{sim}(c, \text{empty}) + 1}{2},\ 0,\ 1\right)$$
   (Or equivalent weighted average across valid sub-grid patches so partial gaps lower the score visibly.)
5. Map score to state (configurable per shelf if needed):
   - `s >= 0.70` → `ShelfState.FULL`
   - `0.30 <= s < 0.70` → `ShelfState.LOW`
   - `s < 0.30` → `ShelfState.EMPTY`
6. Attach `confidence_score = min(1.0, abs(sim_full - sim_empty) * 2.0)` and `method_version = "ref_cmp_v1"`.

*Upgrade path:* If Milestone 0 / pilot measurements miss `>= 90%` recall or `>= 80%` precision, swap in a trained Shelf v2 crop classifier implementing the exact same `ShelfChecker` protocol.

### 2.3 Alert Hysteresis State Machine

Defaults (at `45s` shelf check interval, `N_open = 3` yields `~2.25 min` latency — safely inside the `5 min` goal):

- `N_open = 3` consecutive valid `EMPTY` (or `LOW`) checks to open an alert.
- `M_close = 2` consecutive valid `FULL` checks to auto-resolve.
- `false_alarm_cooldown_sec = 7200` (2 hours) — suppresses re-opening **same-or-lower** severity alerts after a staff member marks **False Alarm** (e.g., a `shelf_low` false alarm suppresses `shelf_low` for 2h, while still allowing `shelf_empty` escalation), unless the owner updates the shelf reference.
- Optional alert snapshots are **ON by default** only after mandatory `PersonBlurFilter.blur_persons`, configurable OFF per store in Settings, and auto-purged by the 30-day retention job.

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> Opening : valid LOW/EMPTY (count < N_open)
    Opening --> Normal : valid FULL (reset counter)
    Opening --> Opening : UNKNOWN (freeze counter)
    Opening --> AlertOpen : N_open consecutive LOW or EMPTY
    AlertOpen --> AlertOpen : LOW escalates to EMPTY in place
    AlertOpen --> Acknowledged : user acknowledges
    AlertOpen --> Closing : valid FULL (count < M_close)
    Acknowledged --> Closing : valid FULL (count < M_close)
    Closing --> AlertOpen : valid LOW/EMPTY (reset close counter)
    Closing --> Closing : UNKNOWN (freeze close counter)
    Closing --> AutoResolved : M_close consecutive FULL
    AlertOpen --> Resolved : user resolves
    Acknowledged --> Resolved : user resolves
    AlertOpen --> FalseAlarmCooldown : user marks false_alarm
    Acknowledged --> FalseAlarmCooldown : user marks false_alarm
    FalseAlarmCooldown --> Normal : cooldown elapsed or reference refreshed
```

## 3. Sales CSV Import & Attention-vs-Sales Join

### 3.1 CSV Contract & Validation Rules

Exact required header columns (UTF-8, optional BOM stripped, order-independent by header name):

| Column | Type | Validation Rule | Error Code |
|---|---|---|---|
| `timestamp` | ISO-8601 datetime | Valid timestamp; if naive (no offset/`Z`), interpret in `store.timezone` and convert to UTC. | `INVALID_TIMESTAMP` |
| `store_id` | UUID or store code | Must match target store for the authenticated upload. | `STORE_MISMATCH` |
| `transaction_id` | Non-empty string | Trimmed, max 128 chars. | `MISSING_TX_ID` |
| `sku` | Non-empty string | Trimmed, max 64 chars. | `MISSING_SKU` |
| `product_name` | Non-empty string | Trimmed, max 256 chars. | `MISSING_PRODUCT_NAME` |
| `category` | Non-empty string | Trimmed, max 128 chars. | `MISSING_CATEGORY` |
| `quantity` | Decimal (`NUMERIC(10,3)`) | Non-zero finite number. Negative values **accepted** as returns/refunds and subtracted from net units/sales. | `INVALID_QUANTITY` |
| `unit_price` | Decimal (`NUMERIC(12,2)`) | Finite, `>= 0`. | `INVALID_PRICE` |
| `discount` | Decimal (`NUMERIC(12,2)`) | Finite, `>= 0` (blank treated as `0.00`). | `INVALID_DISCOUNT` |

- **Dry-run mode:** `POST /api/v1/sales/imports?dry_run=true` validates every row and returns `{ row_count, valid_count, error_count, duplicate_count, errors: [{ line_number, column, code, message }] }` without writing to PostgreSQL.
- **Import mode:** Atomic transaction by default — if any row fails validation, roll back the entire batch and return `422 Unprocessable Entity` with structured line errors. (Configurable partial-import flag is an open edge case in §6.)

### 3.2 Duplicate Prevention

1. **File-level:** Compute `file_sha256` over raw uploaded bytes. Enforce `UNIQUE(store_id, file_sha256)` on `sales_import_batch` — re-uploading the exact file returns `409 Conflict` with the prior batch summary.
2. **Row-level:** For each line in the file, track an `occurrence_index` starting at `0` for identical tuples within the same `transaction_id` (so legitimately scanning the same item twice as two separate POS lines stays distinct while re-importing the same CSV with different formatting/column order is deduplicated):
   ```text
   line_dedup_hash = sha256(
       f"{store_id}|{transaction_id}|{sku}|{quantity:.3f}|{unit_price:.2f}|{discount:.2f}|{occurrence_index}"
   )
   ```
   Enforced via `UNIQUE(store_id, line_dedup_hash)` on `sales_line`.

### 3.3 Zone-Level Attention vs. Sales Join Logic

Join `hourly_zone_metric` with `sales_line` through `zone_product` on `(store_id, zone_id, hour_bucket_utc)`:

- **Store-level totals** always sum `sales_line` directly (never through `zone_product`), so store revenue is never inflated by SKUs placed on multiple shelves.
- **Zone-level comparison** links a `sales_line` to a zone:
  - Default MVP rule: attribute to zones where `zone_product.is_primary = TRUE`; also display a warning badge `"Shared SKU — also linked to N other zone(s)"` when a product maps to `> 1` zone.
  - Derived display metric: `units_per_100_stops = (units_sold / stops_count) * 100` (computed **only** when `stops_count > 0` and `valid_camera_minutes > 0`; otherwise `null` / `unknown`).
- **Mandatory disclaimer (API field + UI subtitle + CSV export footer):**
  > `"Zone-level attention vs. units sold — directional comparison only, not an individual conversion rate."`

## 4. Explainable Promotion Rules Engine

All rules run in plain Python code against PostgreSQL aggregates (`hourly_store_metric`, `hourly_zone_metric`, `sales_line`, `alert`). No machine learning is used in MVP. Nothing applies automatically; the owner approves or rejects every suggestion.

### 4.1 Global Minimum-Data Guard

Before evaluating rules for a store:

- Minimum lookback window: **`>= 14 days`** (for stockout & dwell-vs-sales) and **`>= 28 days`** (for quiet hours).
- Minimum valid camera uptime during store open hours: **`>= 70%`** (`sum(valid_camera_minutes) / sum(scheduled_open_minutes)`).
- Exclude per-date holiday closures listed in `store.open_hours_json.closed_dates` (array of `YYYY-MM-DD` strings in `store.timezone`) from both quiet-hour baselines and uptime denominators.
- Below guard → emit **zero** suggestions and return machine-readable status `{ "status": "insufficient_data", "reasons": [...] }`.

### 4.2 Rule Definitions & Precedence

| Precedence | `rule_code` | Trigger Condition (defaults, stored in `store.promo_config_json`) | Recommendation |
|---|---|---|---|
| **1 (Highest)** | `FREQUENT_STOCKOUT_NO_PROMO` | Confirmed `shelf_empty` alerts (excluding `false_alarm`) `>= 3` in 14d **OR** `empty_open_minutes / valid_open_minutes >= 0.15` (with `>= 10h` valid shelf monitoring). | "Restock earlier / increase facing — do **not** run a promotion on an out-of-stock shelf." **Suppresses `HIGH_DWELL_LOW_SALES` for the same zone/SKU.** |
| **2** | `HIGH_DWELL_LOW_SALES` | Zone `stops_count >= 50` in 14d **AND** zone `stops_count` (or `engaged_count`) `>= 1.5 ×` store zone median **AND** `units_per_100_stops <= 0.5 ×` store/category median **AND** `>= 10` linked sales units across baseline comparison zones **AND** not suppressed by Rule 1. | "High attention with relatively low zone sales — review pricing, shelf signage, or test a limited promotion." |
| **3** | `QUIET_HOURS_OFFER` | `>= 28 days` history (`>= 4` matching weekday observations per `(local_day_of_week, local_hour)` open-hour bucket) **AND** mean `visits_inward` `<= 0.5 ×` overall store open-hour mean **AND** valid uptime in bucket `>= 70%`. | "Recurring quiet window — test a time-limited offer during this hour/day." |

### 4.3 `evidence_json` Payload Structure

```json
{
  "rule_code": "HIGH_DWELL_LOW_SALES",
  "rule_version": "promo_rules_v1",
  "window_start_utc": "2026-12-15T00:00:00Z",
  "window_end_utc": "2026-12-29T00:00:00Z",
  "store_timezone": "Europe/Belgrade",
  "sample_size": {
    "stops_count": 184,
    "engaged_count": 62,
    "units_sold": 11,
    "valid_open_hours": 148.5,
    "uptime_pct": 88.4
  },
  "observed_metrics": {
    "zone_stops_14d": 184,
    "store_median_stops_14d": 95,
    "units_per_100_stops": 5.98,
    "category_median_units_per_100_stops": 16.40
  },
  "thresholds": {
    "min_stops": 50,
    "dwell_ratio_min": 1.5,
    "sales_ratio_max": 0.5
  },
  "explanation": "Zone recorded 1.94x the store median stops (184 vs 95) while linked products averaged 5.98 units per 100 stops (0.36x category median of 16.40).",
  "comparison_disclaimer": "Directional zone-level evidence only, not an individual conversion rate. Do not claim a promotion worked without a matched comparison period."
}
```

### 4.4 Human Approval Lifecycle

`pending` → `approved` | `rejected` (owner only, logs `decided_by_user_id`, `decided_at_utc`, optional `decision_note`), or `expired` if superseded by a newer generation window without action.

## 5. Unit & Edge-Case Test Matrix

| Area | Required Test Cases (TDD Targets) |
|---|---|
| Geometry & crossing | Exact inward crossing, outward crossing, parallel slide ignored, jitter oscillating inside `debounce_sec` counted once, tiny sub-threshold crossing ignored, clamped bbox at frame border. |
| Dwell & stitching | Stop `< 3s` (`is_stop=False`), `3s..14.99s` (`is_stop=True, is_engaged=False`), `>= 15s` (`is_engaged=True`), track ID swaps within `2.5s` and `0.06` radius stitched into 1 stop, swap outside window creates 2 stops, swap beyond radius creates 2 stops, two tracks competing picks nearest, EOF flushes pending sessions, `> max_dwell_sec` flagged. |
| Shelf v1 & hysteresis | Missing reference → `UNKNOWN`, dark frame → `UNKNOWN`, blurred frame → `UNKNOWN`, person overlapping `> 5%` → `UNKNOWN` + counter frozen (not reset), camera shift `> 5%` → `UNKNOWN(camera_moved)`, 2× `EMPTY` does not alert, 3× `EMPTY` opens 1 alert, 4th `EMPTY` updates `last_confirmed_at_utc` without duplicate alert, `LOW` escalates to `EMPTY` in place, 2× `FULL` auto-resolves, `false_alarm` suppresses re-open during cooldown. |
| Sales CSV import | Valid file imports, BOM stripped, naive timestamp interpreted in `store.timezone` (including DST day), mismatched `store_id` rejected, negative price rejected, identical file SHA-256 rejected (`409`), reordered rows deduplicated via `line_dedup_hash`, legitimate duplicate POS line preserved via `occurrence_index`, multi-zone SKU doesn't double-count store revenue. |
| Promotion rules | `< 14d` history returns `insufficient_data`, `< 70%` uptime returns `insufficient_data`, Rule 1 (`FREQUENT_STOCKOUT_NO_PROMO`) suppresses Rule 2 for same zone, Rule 3 requires `>= 4` matching weekdays, every suggestion includes `sample_size`, `evidence_json`, and `comparison_disclaimer`. |

## 6. Locked Owner Decisions (Recorded 2026-12-29)

1. **Multi-zone SKU sales attribution:** Attribute sales to `zone_product.is_primary = TRUE` and display a shared-SKU badge on secondary zones. Store-level totals sum `sales_line` directly.
2. **Sales CSV returns & atomicity:** Accept negative `quantity` rows (subtracting returns from net units/sales). Keep atomic batch rollback on malformed rows alongside `?dry_run=true`.
3. **Long shelf occlusion (`> 600s`):** Transition to `UNKNOWN`, **reset** pending open/close hysteresis counters, and emit `camera_degraded`.
4. **False-alarm cooldown (`7200s`):** Suppress same-or-lower severity for 2 hours (`shelf_low` false alarm suppresses `shelf_low`, while still allowing `shelf_empty` escalation).
5. **Closed days / holidays:** Support `closed_dates` (`YYYY-MM-DD` array inside `store.open_hours_json`), excluded from quiet-hour baselines and uptime penalties.
6. **Dense-crowd track stitching:** Use tighter conservative bounds (`stitch_window_sec = 2.5`, `stitch_radius_norm = 0.06`) to prefer occasional split stops over false merges.
7. **Alert snapshots:** Enabled (`ON`) by default **only after mandatory `PersonBlurFilter.blur_persons`**, configurable `OFF` per store in Settings, and auto-purged by the 30-day retention job.
