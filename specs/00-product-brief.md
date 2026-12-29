# 00 — ShelfSense Product Brief

> **Single source of truth for MVP scope, non-goals, privacy mandates, and measurable evaluation targets.**
> All numerical targets in Section 5 are **initial goals to measure**, not guarantees.

## 1. Problem & Product Goal

ShelfSense uses existing store CCTV or shelf cameras to measure anonymous shopper foot-traffic and shelf availability on a single local store computer. It pairs camera attention signals with imported point-of-sale CSV data so the store owner can:

- Restock empty or low shelves faster.
- Understand store demand by hour, day, month, and season (e.g., Christmas).
- Evaluate explainable, data-backed promotion ideas without relying on guesswork or cloud video processing.

### Users

- **MVP:** Store owner / manager (`owner` role) and floor staff (`staff` role).
- **Future (out of scope for MVP):** Product vendors (suppliers/brands).

## 2. MVP Scope

### In-Scope Features

| Pillar | Capability |
|---|---|
| a) Entrance counting | Count anonymous visitors entering the store across a directed entrance line. |
| b) Zone dwell | Measure how many people stop (`>= 3s`) and engage (`>= 15s`) in each defined aisle zone or shelf region, with configurable thresholds. |
| c) Shelf monitoring & alerts | Detect `full`, `low`, `empty`, or `unknown` shelf status when unoccluded, confirm across multiple checks, and open at most one alert per shelf (`acknowledge`, `resolve`, `false_alarm`, auto-resolve on restock). |
| d) Sales import & comparison | Import CSV sales (`timestamp, store_id, transaction_id, sku, product_name, category, quantity, unit_price, discount`), validate rows, prevent duplicates, and show **zone-level attention vs. units sold** (explicitly labelled as not an individual conversion rate). |
| e) Web dashboard | Provide authenticated dashboard pages with date filters and CSV export: **Overview**, **Zones** (with heatmap), **Shelves and alerts**, **Sales**, **Promotions**, **Cameras and setup**, **Settings**. |
| f) Promotion suggestions | Run simple, explainable rules (high dwell + low sales, recurring quiet hours, frequent stockouts = restock instead of promote). Display underlying data, sample size, and date range. Owner approves or rejects; nothing applies automatically. |

### Setup Features

- Add a camera (name, file path or RTSP stream reference, store, timezone).
- Draw normalized zones on a still frame: entrance line, aisle zones, shelf regions.
- Link each zone or shelf region to one or more products/categories.
- Capture person-blurred reference images of each shelf when `full` and when `empty`.

### Analytics Reliability Requirements

- Handle temporary track losses and blocked views without double-counting stops.
- Evaluate shelf status only when no person blocks the region.
- Report `unknown` and surface a warning when a camera is offline, moved, or has poor image quality; **never report zero** or `empty` during degraded periods.

### Demo Mode

- Provide a clearly labelled **Demo Mode** populated exclusively with synthetic data (`is_demo = true`) so every dashboard view, chart, alert action, and promotion rule can be exercised without live cameras.
- Display a persistent visual indicator whenever demo data is being viewed.

## 3. Explicit Out-of-Scope Boundaries

The following capabilities must **not** be built in the MVP:

- Facial recognition or biometric identification.
- Identifying or tracking individuals across cameras or visits.
- Age, gender, or emotion detection.
- Gaze tracking.
- Theft accusations or loss-prevention profiling.
- Visual SKU-level recognition of every product on shelves.
- Vendor / supplier portal.
- Payment processing or automated POS/pricing updates.
- Cloud video streaming, multi-store orchestration, Kafka, or Kubernetes.

## 4. Mandatory Privacy, Security & Legal Guardrails

1. **Local-only processing:** All video decoding, inference, and tracking execute on one local computer in the store. No raw video leaves the host.
2. **No raw video saved by default:** Persist events, counts, and hourly aggregates only. Temporary test clips remain local and outside Git.
3. **Ephemeral anonymous tracking:** Track session IDs are temporary and random, scoped to one camera run, never linked across cameras.
4. **No biometrics:** No face embeddings, appearance vectors, or personal identifiers.
5. **Mandatory person-blurring:** Any saved image (shelf reference or optional alert snapshot) must blur all detected people before hitting disk.
6. **Configurable retention:** Default **30 days** for detailed events (`visit_event`, `dwell_event`, `shelf_observation`) and alert snapshots; anonymized hourly aggregates and imported sales records remain for seasonal trends.
7. **Access control & transport security:** Login required with roles (`owner`, `staff`). Encrypt remote LAN/browser connections (local TLS reverse proxy).
8. **Credential hygiene:** Camera RTSP passwords and service secrets live in environment variables only — never in source code, database plaintext, or logs.
9. **Commercial licence gate:** Every model, weight file, and library requires a verified permissive commercial licence recorded in `LICENSES.md` (no AGPL/GPL models such as standard `ultralytics` YOLOv8/v11 unless explicitly approved).

### Template Shopper Notice (Legal Review Required)

> **Warning:** This is an informational template only. **Qualified legal counsel must review and adapt this notice** (e.g., for GDPR or local surveillance law, signage placement, data controller identity, retention disclosures, and employee notice rules) **before any real-store deployment.**

```text
NOTICE: VIDEO ANALYTICS IN OPERATION

This store uses cameras for operational analytics: counting anonymous foot
traffic entering the store, measuring general aisle dwell times, and checking
whether shelves need restocking.

- Video is processed locally in this store and is NOT saved as recordings.
- No facial recognition, identity tracking, or demographic analysis is used.
- Only anonymous counts and time totals are retained. Any calibration image
  automatically blurs people.

Data Controller: [STORE LEGAL ENTITY NAME]
Contact / Privacy Inquiries: [EMAIL OR PHONE]
More information is available at the front desk / [URL].
```

## 5. Measurable Evaluation Targets

These metrics are **initial engineering goals to measure against hand-labelled consented video**, not contractual guarantees or achieved results:

| Metric | Initial Target (Goal) | Evaluation Method |
|---|---|---|
| Visitor count error | `< 10%` | `|predicted_inward - gt_inward| / max(gt_inward, 1)` on labelled clips |
| Empty-shelf event recall | `>= 90%` | Matched ground-truth empty events / total ground-truth empty events |
| Alert precision | `>= 80%` | True-positive shelf alerts / total opened shelf alerts |
| Empty-shelf alert latency | `<= 5 minutes` | Time from shelf becoming visibly empty & unoccluded to alert opening |

### Required Stress-Test Scenarios

Evaluation must test and report measured behaviour under:

1. Crowds and overlapping shoppers.
2. Poor or changing lighting (glare, shadows, evening dimming).
3. Blocked views (shoppers or carts lingering in front of shelves).
4. Moved or bumped cameras.
5. Lost internet / backend API downtime (offline buffering and recovery).

## 6. Deliverables & Quality Baseline

- Unit tests for line crossing, dwell/stitching, shelf hysteresis/alerts, and CSV import.
- CLI evaluation tool comparing system output against hand-labelled video manifests.
- Structured JSON logs, automatic RTSP reconnection, and a system health endpoint/page.
- `README.md` with setup, run, and test instructions plus a `.env.example` template.
- Hardware requirements: runs on **CPU** for testing and uses a **GPU** automatically if available. No camera-per-host capacity promises may be made prior to benchmarking on target hardware.
