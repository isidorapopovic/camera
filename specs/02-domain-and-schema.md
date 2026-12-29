# 02 — Domain Model, Database Schema & Event Contracts

This document specifies the PostgreSQL schema (managed via SQLAlchemy + Alembic), coordinate/timezone invariants, hourly aggregates, retention rules, and the idempotent event ingestion envelope.

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    STORE ||--o{ USER : employs
    STORE ||--o{ CAMERA : owns
    STORE ||--o{ ZONE : contains
    STORE ||--o{ PRODUCT : catalogs
    STORE ||--o{ SALES_IMPORT_BATCH : receives
    STORE ||--o{ SALES_TRANSACTION : records
    STORE ||--o{ PROMOTION_SUGGESTION : reviews
    STORE ||--o{ HOURLY_STORE_METRIC : aggregates

    CAMERA ||--o{ ZONE : frames
    CAMERA ||--o{ VISIT_EVENT : emits
    CAMERA ||--o{ DWELL_EVENT : emits
    CAMERA ||--o{ SHELF_OBSERVATION : emits
    CAMERA ||--o{ ALERT : raises

    ZONE ||--o{ ZONE_PRODUCT : links
    PRODUCT ||--o{ ZONE_PRODUCT : linked_to
    ZONE ||--o{ SHELF_REFERENCE : references
    ZONE ||--o{ VISIT_EVENT : crosses
    ZONE ||--o{ DWELL_EVENT : tracks
    ZONE ||--o{ SHELF_OBSERVATION : evaluates
    ZONE ||--o{ ALERT : alerts_for
    ZONE ||--o{ HOURLY_ZONE_METRIC : aggregates
    ZONE ||--o{ PROMOTION_SUGGESTION : informs

    SHELF_OBSERVATION ||--o{ ALERT : triggers
    SALES_IMPORT_BATCH ||--o{ SALES_TRANSACTION : imports
    SALES_TRANSACTION ||--o{ SALES_LINE : contains
    PRODUCT ||--o{ SALES_LINE : sold_as
    PRODUCT ||--o{ PROMOTION_SUGGESTION : targets
```

## 2. Core & Supporting Tables (PostgreSQL)

All primary keys are `UUID` (generated via `gen_random_uuid()` or UUIDv4). All timestamps use `TIMESTAMPTZ` stored strictly in **UTC**.

### 2.1 Configuration & Setup Tables

#### `store`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `name` | `TEXT` | `NOT NULL` | Display name |
| `timezone` | `TEXT` | `NOT NULL` | IANA timezone (e.g., `Europe/Belgrade`) |
| `event_retention_days` | `INTEGER` | `NOT NULL DEFAULT 30 CHECK (>= 1)` | Retention for detailed events & snapshots |
| `dwell_stop_sec` | `NUMERIC(6,2)` | `NOT NULL DEFAULT 3.0 CHECK (> 0)` | Threshold for a `stop` |
| `dwell_engaged_sec` | `NUMERIC(6,2)` | `NOT NULL DEFAULT 15.0 CHECK (>= dwell_stop_sec)` | Threshold for `engaged` dwell |
| `open_hours_json` | `JSONB` | `NOT NULL` | Per-weekday open/close local windows (used by uptime & quiet-hour rules) |
| `promo_config_json` | `JSONB` | `NOT NULL DEFAULT '{}'` | Stored threshold overrides for promotion rules |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | Clearly marks synthetic demo store |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

#### `user`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `email` | `TEXT` | `NOT NULL UNIQUE` | Stored lowercased |
| `password_hash` | `TEXT` | `NOT NULL` | `Argon2id` hash |
| `role` | `TEXT` | `NOT NULL CHECK (role IN ('owner', 'staff'))` | RBAC role |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `last_login_utc` | `TIMESTAMPTZ` | `NULL` | |

*Index:* `(store_id, role)`.

#### `camera`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `name` | `TEXT` | `NOT NULL` | e.g., `Front Entrance`, `Beverage Aisle` |
| `source_type` | `TEXT` | `NOT NULL CHECK (source_type IN ('file', 'rtsp'))` | |
| `source_ref` | `TEXT` | `NOT NULL` | File path or sanitized RTSP URL (no password) |
| `credentials_env_key` | `TEXT` | `NULL` | Env var name holding secret credentials |
| `target_person_fps` | `NUMERIC(4,2)` | `NOT NULL DEFAULT 6.0 CHECK (BETWEEN 1.0 AND 30.0)` | Recommended range `5.0–10.0` |
| `shelf_check_interval_sec` | `INTEGER` | `NOT NULL DEFAULT 45 CHECK (BETWEEN 10 AND 300)` | Recommended range `30–60` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'unknown' CHECK (status IN ('online', 'degraded', 'offline', 'unknown'))` | Never inferred as zero traffic |
| `last_heartbeat_utc` | `TIMESTAMPTZ` | `NULL` | Updated by `/api/v1/ingest/heartbeat` |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Index:* `(store_id, status)`.

#### `zone`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | Denormalized for fast store-scoped indexing |
| `camera_id` | `UUID` | `NOT NULL FK -> camera(id) ON DELETE CASCADE` | |
| `name` | `TEXT` | `NOT NULL` | |
| `zone_type` | `TEXT` | `NOT NULL CHECK (zone_type IN ('entrance_line', 'aisle', 'shelf'))` | |
| `polygon_norm` | `JSONB` | `NOT NULL` | Array of `[x, y]` floats in `[0.0, 1.0]`; 2 pts for `entrance_line`, `>= 3` pts for `aisle`/`shelf` |
| `inward_vector` | `JSONB` | `NULL` | `[dx, dy]` unit vector; required iff `zone_type = 'entrance_line'` |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `updated_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*CHECK constraint:* `(zone_type = 'entrance_line' AND inward_vector IS NOT NULL) OR (zone_type <> 'entrance_line' AND inward_vector IS NULL)`.
*Index:* `(store_id, camera_id, zone_type) WHERE is_active`.

#### `product`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `sku` | `TEXT` | `NOT NULL` | |
| `name` | `TEXT` | `NOT NULL` | |
| `category` | `TEXT` | `NOT NULL` | |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | |

*Unique:* `(store_id, sku)`. *Index:* `(store_id, category)`.

#### `zone_product`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `zone_id` | `UUID` | `NOT NULL FK -> zone(id) ON DELETE CASCADE` | |
| `product_id` | `UUID` | `NOT NULL FK -> product(id) ON DELETE CASCADE` | |
| `is_primary` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | Guards against double-counting multi-zone SKUs |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Primary Key:* `(zone_id, product_id)`. *Index:* `(product_id)`.

#### `shelf_reference` (supporting table)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `zone_id` | `UUID` | `NOT NULL FK -> zone(id) ON DELETE CASCADE` | Must reference `zone_type = 'shelf'` |
| `reference_type` | `TEXT` | `NOT NULL CHECK (reference_type IN ('full', 'empty'))` | |
| `image_path` | `TEXT` | `NOT NULL` | Local `/data/media/...` path; **must be person-blurred** |
| `checksum_sha256` | `TEXT` | `NOT NULL` | Integrity check for worker cache |
| `captured_by_user_id` | `UUID` | `NULL FK -> user(id) ON DELETE SET NULL` | |
| `captured_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | |

*Partial unique index:* `(zone_id, reference_type) WHERE is_active`.

---

### 2.2 Detailed Vision Event Tables (30-day Default Retention)

#### `visit_event`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `event_id` | `UUID` | `NOT NULL UNIQUE` | Idempotency key from vision worker |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `camera_id` | `UUID` | `NOT NULL FK -> camera(id) ON DELETE CASCADE` | |
| `zone_id` | `UUID` | `NOT NULL FK -> zone(id) ON DELETE CASCADE` | `entrance_line` |
| `direction` | `TEXT` | `NOT NULL CHECK (direction IN ('inward', 'outward'))` | Visitor counts use `inward` |
| `track_session_id` | `UUID` | `NOT NULL` | Ephemeral random ID; purged on retention |
| `occurred_at_utc` | `TIMESTAMPTZ` | `NOT NULL` | |
| `source_clock_type` | `TEXT` | `NOT NULL CHECK (source_clock_type IN ('video_pts', 'capture_wall'))` | |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |
| `received_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Indexes:* `(store_id, occurred_at_utc)`, `(camera_id, occurred_at_utc)`, `(zone_id, occurred_at_utc)`.

#### `dwell_event`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `event_id` | `UUID` | `NOT NULL UNIQUE` | Idempotency key |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `camera_id` | `UUID` | `NOT NULL FK -> camera(id) ON DELETE CASCADE` | |
| `zone_id` | `UUID` | `NOT NULL FK -> zone(id) ON DELETE CASCADE` | `aisle` or `shelf` |
| `track_session_id` | `UUID` | `NOT NULL` | Ephemeral random ID; purged on retention |
| `entered_at_utc` | `TIMESTAMPTZ` | `NOT NULL` | |
| `exited_at_utc` | `TIMESTAMPTZ` | `NOT NULL CHECK (exited_at_utc >= entered_at_utc)` | |
| `duration_sec` | `NUMERIC(8,2)` | `NOT NULL CHECK (>= 0)` | |
| `is_stop` | `BOOLEAN` | `NOT NULL` | `duration_sec >= store.dwell_stop_sec` |
| `is_engaged` | `BOOLEAN` | `NOT NULL` | `duration_sec >= store.dwell_engaged_sec` |
| `stitched_segments` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (>= 1)` | Count of stitched track fragments |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |
| `received_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Indexes:* `(store_id, entered_at_utc)`, `(camera_id, entered_at_utc)`, `(zone_id, entered_at_utc)`.

#### `shelf_observation`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `event_id` | `UUID` | `NOT NULL UNIQUE` | Idempotency key |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `camera_id` | `UUID` | `NOT NULL FK -> camera(id) ON DELETE CASCADE` | |
| `zone_id` | `UUID` | `NOT NULL FK -> zone(id) ON DELETE CASCADE` | `shelf` |
| `observed_at_utc` | `TIMESTAMPTZ` | `NOT NULL` | |
| `state` | `TEXT` | `NOT NULL CHECK (state IN ('full', 'low', 'empty', 'unknown'))` | |
| `confidence_score` | `NUMERIC(5,4)` | `NULL CHECK (confidence_score IS NULL OR confidence_score BETWEEN 0 AND 1)` | `NULL` when `state = 'unknown'` |
| `unknown_reason` | `TEXT` | `NULL CHECK (unknown_reason IS NULL OR unknown_reason IN ('occluded_by_person', 'camera_offline', 'camera_moved', 'poor_image', 'missing_reference'))` | Non-null iff `state = 'unknown'` |
| `method_version` | `TEXT` | `NOT NULL` | e.g., `ref_cmp_v1` |
| `blurred_snapshot_path` | `TEXT` | `NULL` | Optional local blurred image |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |
| `received_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Indexes:* `(store_id, observed_at_utc)`, `(zone_id, observed_at_utc DESC)`, `(camera_id, observed_at_utc)`.

#### `alert`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `camera_id` | `UUID` | `NOT NULL FK -> camera(id) ON DELETE CASCADE` | |
| `zone_id` | `UUID` | `NULL FK -> zone(id) ON DELETE CASCADE` | Required for shelf alerts; null for camera-level alerts |
| `alert_type` | `TEXT` | `NOT NULL CHECK (alert_type IN ('shelf_low', 'shelf_empty', 'camera_offline', 'camera_degraded'))` | |
| `severity` | `TEXT` | `NOT NULL CHECK (severity IN ('low', 'empty', 'warning'))` | |
| `status` | `TEXT` | `NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'auto_resolved', 'false_alarm'))` | |
| `opened_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `last_confirmed_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `acknowledged_by_user_id` | `UUID` | `NULL FK -> user(id) ON DELETE SET NULL` | |
| `acknowledged_at_utc` | `TIMESTAMPTZ` | `NULL` | |
| `resolved_by_user_id` | `UUID` | `NULL FK -> user(id) ON DELETE SET NULL` | Null on `auto_resolved` |
| `resolved_at_utc` | `TIMESTAMPTZ` | `NULL` | |
| `resolution_note` | `TEXT` | `NULL` | |
| `trigger_observation_id` | `UUID` | `NULL FK -> shelf_observation(id) ON DELETE SET NULL` | Set null if raw observation purged |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |

*Partial unique index (enforces "one open alert per shelf"):*
```sql
CREATE UNIQUE INDEX uq_one_open_shelf_alert
ON alert (zone_id)
WHERE status IN ('open', 'acknowledged')
  AND alert_type IN ('shelf_low', 'shelf_empty');
```
*Partial unique index (one open camera alert per camera/type):*
```sql
CREATE UNIQUE INDEX uq_one_open_camera_alert
ON alert (camera_id, alert_type)
WHERE status IN ('open', 'acknowledged')
  AND alert_type IN ('camera_offline', 'camera_degraded');
```
*Indexes:* `(store_id, status, opened_at_utc DESC)`, `(zone_id, opened_at_utc DESC)`.

---

### 2.3 Sales & Promotion Tables

#### `sales_import_batch` (supporting table)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `uploaded_by_user_id` | `UUID` | `NULL FK -> user(id) ON DELETE SET NULL` | |
| `filename` | `TEXT` | `NOT NULL` | Original uploaded filename (sanitized) |
| `file_sha256` | `TEXT` | `NOT NULL` | Prevents re-importing the identical file |
| `row_count` | `INTEGER` | `NOT NULL` | Total CSV data rows |
| `imported_count` | `INTEGER` | `NOT NULL` | Rows persisted |
| `error_count` | `INTEGER` | `NOT NULL` | Rows rejected |
| `status` | `TEXT` | `NOT NULL CHECK (status IN ('completed', 'failed'))` | |
| `imported_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

*Unique:* `(store_id, file_sha256)`.

#### `sales_transaction`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `external_transaction_id` | `TEXT` | `NOT NULL` | POS `transaction_id` |
| `occurred_at_utc` | `TIMESTAMPTZ` | `NOT NULL` | Parsed from CSV timestamp + store TZ if naive |
| `import_batch_id` | `UUID` | `NOT NULL FK -> sales_import_batch(id) ON DELETE RESTRICT` | |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |

*Unique:* `(store_id, external_transaction_id)`. *Index:* `(store_id, occurred_at_utc)`.

#### `sales_line`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `transaction_id` | `UUID` | `NOT NULL FK -> sales_transaction(id) ON DELETE CASCADE` | |
| `product_id` | `UUID` | `NULL FK -> product(id) ON DELETE SET NULL` | Upserted by `(store_id, sku)` during import |
| `sku` | `TEXT` | `NOT NULL` | Raw CSV value retained for audit |
| `product_name` | `TEXT` | `NOT NULL` | |
| `category` | `TEXT` | `NOT NULL` | |
| `quantity` | `NUMERIC(10,3)` | `NOT NULL` | Supports weighed items and returns (see edge cases in `specs/04-analytics-and-promos.md`) |
| `unit_price` | `NUMERIC(12,2)` | `NOT NULL CHECK (>= 0)` | |
| `discount` | `NUMERIC(12,2)` | `NOT NULL DEFAULT 0 CHECK (>= 0)` | Line-level discount amount |
| `net_amount` | `NUMERIC(12,2)` | `NOT NULL` | Computed server-side: `(quantity * unit_price) - discount` |
| `line_dedup_hash` | `TEXT` | `NOT NULL` | Row-level deduplication hash (see `specs/04-analytics-and-promos.md`) |
| `occurred_at_utc` | `TIMESTAMPTZ` | `NOT NULL` | Denormalized from transaction for fast hourly joins |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |

*Unique:* `(store_id, line_dedup_hash)`. *Indexes:* `(store_id, occurred_at_utc)`, `(store_id, product_id, occurred_at_utc)`.

#### `promotion_suggestion`
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | `PK` | |
| `store_id` | `UUID` | `NOT NULL FK -> store(id) ON DELETE CASCADE` | |
| `zone_id` | `UUID` | `NULL FK -> zone(id) ON DELETE SET NULL` | |
| `product_id` | `UUID` | `NULL FK -> product(id) ON DELETE SET NULL` | |
| `rule_code` | `TEXT` | `NOT NULL CHECK (rule_code IN ('HIGH_DWELL_LOW_SALES', 'QUIET_HOURS_OFFER', 'FREQUENT_STOCKOUT_NO_PROMO'))` | |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'expired'))` | Human decision required |
| `title` | `TEXT` | `NOT NULL` | |
| `recommendation_text` | `TEXT` | `NOT NULL` | Plain-language action |
| `window_start_utc` | `TIMESTAMPTZ` | `NOT NULL` | Evidence date range start |
| `window_end_utc` | `TIMESTAMPTZ` | `NOT NULL` | Evidence date range end |
| `sample_size_json` | `JSONB` | `NOT NULL` | Stops, visits, transactions, valid hours |
| `evidence_json` | `JSONB` | `NOT NULL` | Full rule evidence payload (`specs/04-analytics-and-promos.md`) |
| `comparison_disclaimer` | `TEXT` | `NOT NULL` | Mandatory comparison-period caveat |
| `decided_by_user_id` | `UUID` | `NULL FK -> user(id) ON DELETE SET NULL` | |
| `decided_at_utc` | `TIMESTAMPTZ` | `NULL` | |
| `decision_note` | `TEXT` | `NULL` | |
| `created_at_utc` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `is_demo` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | |

*Indexes:* `(store_id, status, created_at_utc DESC)`, `(store_id, rule_code, window_end_utc DESC)`.

---

### 2.4 Hourly Aggregate Tables (Long-Term Trend Queries)

Retained beyond the 30-day raw-event window so seasonal charts (e.g., month-over-month, Christmas) never scan raw event tables.

#### `hourly_store_metric`
- **Unique Key:** `(store_id, bucket_start_utc)` (UTC hour truncated via `date_trunc('hour', ts)`).
- **Columns:** `store_id`, `bucket_start_utc`, `visits_inward`, `visits_outward`, `sales_units`, `sales_net_amount`, `transaction_count`, `valid_camera_minutes`, `unknown_minutes`, `is_demo`, `updated_at_utc`.

#### `hourly_zone_metric`
- **Unique Key:** `(store_id, zone_id, bucket_start_utc)`.
- **Columns:** `store_id`, `zone_id`, `bucket_start_utc`, `stops_count`, `engaged_count`, `total_dwell_sec`, `shelf_checks_full`, `shelf_checks_low`, `shelf_checks_empty`, `shelf_checks_unknown`, `valid_camera_minutes`, `unknown_minutes`, `is_demo`, `updated_at_utc`.

*Unknown-vs-zero invariant:* Dashboard queries display `unknown` (hashed/gap indicator) whenever `valid_camera_minutes = 0` or `shelf_checks_unknown > 0` with zero valid checks — never `0`.

## 3. Timezone, Geometry & Retention Rules

1. **UTC storage, store-timezone display:**
   - All timestamps are persisted in UTC (`TIMESTAMPTZ`).
   - API endpoints return ISO-8601 UTC strings (`...Z`) plus store `timezone` metadata.
   - Local hour-of-day, weekday, day, and month grouping converts via PostgreSQL `bucket_start_utc AT TIME ZONE store.timezone`, keeping DST spring-forward/fall-back buckets unambiguous because storage keys stay in UTC.
2. **Normalized `[0..1]` geometry:**
   - Every vertex `(x, y)` in `zone.polygon_norm` satisfies `0.0 <= x <= 1.0` and `0.0 <= y <= 1.0` with origin `(0, 0)` at top-left.
   - Resolution changes (e.g., 1080p → 720p sub-stream) require zero migration of saved zones.
3. **Retention purge job:**
   - Deletes rows from `visit_event`, `dwell_event`, and `shelf_observation` where `occurred_at_utc` / `entered_at_utc` / `observed_at_utc < now() - make_interval(days => store.event_retention_days)`.
   - Deletes associated expired blurred snapshot files from `/data/media/snapshots/`.
   - Preserves `shelf_reference`, `hourly_store_metric`, `hourly_zone_metric`, `sales_*`, and `promotion_suggestion`.

## 4. Idempotent Event Ingestion Envelope

Worker batches posted to `POST /api/v1/ingest/events` contain an array of envelopes:

```json
{
  "schema_version": 1,
  "events": [
    {
      "event_id": "550e8400-e29b-41d4-a716-446655440000",
      "schema_version": 1,
      "store_id": "11111111-1111-4111-8111-111111111111",
      "camera_id": "22222222-2222-4222-8222-222222222222",
      "occurred_at_utc": "2026-12-29T09:15:30.250Z",
      "source_clock_type": "capture_wall",
      "type": "dwell_event",
      "payload": {
        "zone_id": "33333333-3333-4333-8333-333333333333",
        "track_session_id": "44444444-4444-4444-8444-444444444444",
        "entered_at_utc": "2026-12-29T09:15:12.100Z",
        "exited_at_utc": "2026-12-29T09:15:30.250Z",
        "duration_sec": 18.15,
        "is_stop": true,
        "is_engaged": true,
        "stitched_segments": 2
      }
    }
  ]
}
```

### Supported `type` Values

- `visit_event` → inserts into `visit_event` and updates `hourly_store_metric`.
- `dwell_event` → inserts into `dwell_event` and updates `hourly_zone_metric`.
- `shelf_observation` → inserts into `shelf_observation`, updates `hourly_zone_metric`, and runs alert hysteresis state transitions (`alert`).
- `camera_health` → updates `camera.status` / `last_heartbeat_utc`, manages `camera_offline` / `camera_degraded` alerts, and tracks `unknown_minutes` in hourly aggregates.

### Idempotency Semantics

- Each event insert executes `INSERT ... ON CONFLICT (event_id) DO NOTHING RETURNING id`.
- Hourly aggregate increments and alert hysteresis triggers execute **only when a row was actually inserted** (`RETURNING id` is non-empty), guaranteeing retries never double-count totals or advance hysteresis counters twice.
- Endpoint responds `200 OK` with `{ "accepted": [...], "duplicates": [...], "rejected": [...] }` so the SQLite shipper can safely acknowledge both `accepted` and `duplicates`.
