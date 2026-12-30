# ShelfSense — Executive Technical & Pilot Readiness Brief

**Version:** `v0.4.0-defense-in-depth` (`main`)  
**Date:** 2026-12-30  
**Audience:** Store Owner / Business Decision-Maker / Business Mentor  
**Status:** Software-ready for a controlled single-store pilot (pending legal review & physical CCTV validation)

---

## 1. What ShelfSense Solves & Single-PC Cost/Privacy Advantage

Retail managers routinely spot empty shelves too late and run discounts without knowing whether slow sales stem from low foot traffic, poor pricing or placement, or missing stock. ShelfSense combines existing store CCTV or shelf cameras with standard point-of-sale CSV exports to turn store activity into clear, auditable operational signals.

| Capability | What ShelfSense Delivers Today |
|---|---|
| **Visitor flow** | Counts anonymous shoppers crossing a configured doorway line and summarizes traffic by hour, day, and month in the store's local timezone. |
| **Zone dwell vs. POS sales** | Measures stops (`>= 3s`) and engaged visits (`>= 15s`) per aisle or shelf zone and aligns them with imported 9-column POS sales CSVs — explicitly labelled as a **zone-level comparison**, never an individual shopper conversion rate. |
| **Low / empty shelf alerts** | Compares unoccluded shelf views against person-blurred `full` and `empty` reference images, requires multiple consistent checks before alerting to prevent flicker, enforces at most one open alert per shelf, streams live alerts to the dashboard, and auto-closes on restock. |
| **Explainable restock & promo rules** | Runs three plain-code rules (zero black-box ML): **(1) Frequent stockouts** (*restock earlier — suppresses promotions*), **(2) High dwell + low sales** (*review price or test promo*), and **(3) Recurring quiet hours** (*test time-limited offer*, excluding closed days/holidays). Every card displays sample size, date window, and numbers; an `owner` must approve or reject manually — nothing applies automatically. |
| **Live blurred camera wall** | Displays RAM-only MJPEG/JPEG camera previews (`maxsize=1`, `15s` TTL, zero disk or DB writes) with irreversible `PersonBlurFilter` permanently locked ON *before* toggleable zone/track/shelf HUD overlays, click-to-expand Inspector Modal, honest offline fallback (`UNKNOWN`), and **`SYNTHETIC DEMO SIMULATION`** for demo stores. |

**Why single-PC local deployment matters:** Video decoding, AI detection, database storage, and the dashboard run via Docker Compose on **one computer inside the store**. No video leaves the building, which eliminates cloud video ingress and storage fees, avoids internet bandwidth bottlenecks, and keeps buffering events locally in SQLite WAL if the API or network restarts.

**Verified software baseline on `main`:** `75/75` vision tests, `123/123` backend, integration & security tests (`97` + `26`), `21/21` frontend tests (`219` total), `0` `pip-audit` Python CVEs, `0` runtime npm vulnerabilities, `15/15` Playwright Browser Security E2E checks (`0` CSP violations, Caddy `:8443` HSTS + `Secure` cookies, `/docs`/`/redoc`/`/openapi.json` `404`), `200`-action Playwright UI chaos audit (`PASS`: `0` page/console errors, `0` HTTP `5xx`), clean `vite build`, validated Docker Compose config, and `5/5` GitHub Actions CI jobs.

---

## 2. Privacy-by-Design & Permissive Commercial Licensing Summary

### Built-In Privacy & Security Safeguards
- **Local-only processing, zero video recording:** Streams are analyzed in memory on the store PC; raw video is neither uploaded nor saved by default.
- **Anonymous counting only:** Tracking uses temporary, random session IDs (ByteTrack motion/IoU only). ShelfSense contains **no** facial recognition, biometric templates, cross-camera or cross-visit identity tracking, age/gender/emotion inference, gaze tracking, or theft profiling.
- **Mandatory fail-closed person blurring:** Every saved shelf reference image and optional alert verification crop passes through irreversible Gaussian blurring over detected people before touching disk. On non-demo stores, if ONNX person-detector weights are missing or fail to load, the API returns HTTP `503` and writes **zero bytes** to disk.
- **30-day raw auto-purge:** A configurable retention job removes detailed raw events (`visit_event`, `dwell_event`, `shelf_observation`) and expired snapshot/alert images older than `store.event_retention_days` (default `30` days), while preserving anonymous hourly aggregates, shelf references, sales records, and promotion history.
- **Access control, credential hygiene & local TLS:** Argon2id password hashing with `HttpOnly` cookie sessions (`owner` full control; `staff` read-only setup/settings/promos with alert triage), worker `INGEST_API_KEY` isolation, env-var-only RTSP credentials scrubbed from all logs and errors, and Caddy local HTTPS termination (`flush_interval -1` for unbuffered SSE alerts).
- **RAM-only live blurred previews:** Overview previews keep at most 1 JPEG per camera in backend RAM (`maxsize=1`, `15s` TTL, zero bytes written to disk or PostgreSQL). `PersonBlurFilter` runs irreversibly *before* HUD overlays are drawn and cannot be disabled from the UI.
- **Automated security matrix & 5-job CI gate:** A dynamic **7-actor / 51-route auth & cross-tenant isolation matrix**, fuzz/traversal/formula-injection/oversized-JPEG tests, and atomic row-locking (`.with_for_update()` returning `[200, 409]` on concurrent alert/promo triage) run in a **5-job GitHub Actions CI pipeline** (`license-and-hygiene`, `vision-tests`, `backend-and-security-tests`, `frontend-and-compose`, `browser-security-e2e`).
- **Browser-to-Postgres E2E security controls:** Enforces sliding-window login `429` throttling (`Retry-After`) + uniform `401` responses, `ALLOWED_VIDEO_DIR` & RTSP SSRF path/scheme jails (blocking metadata, Windows drives & internal services), pure-ASGI `Origin`/`Referer` CSRF rejection (`403`), `extra="forbid"` mass-assignment guards, chunked `413` upload/stream caps, multi-tab logout SSE/MJPEG revocation (`401`), single-value Caddy+FastAPI security headers (`defer`), and `HttpOnly` + `SameSite=Lax` + `Secure` cookies over Caddy `:8443`.
- **Defense-in-depth store-appliance hardening (`v0.4.0`):** Hides OpenAPI/Swagger (`ENABLE_API_DOCS=false` → `404`), fails closed on weak/placeholder secrets when `APP_ENV=production|pilot`, enforces strict `script-src 'self'` CSP + `Permissions-Policy` + HSTS (production static `vite preview` bundle, `0` CSP violations), blocks PNG/JPEG header pixel bombs (`<= 4096×4096`, `<= 16 MP`) prior to `cv2.imdecode`, records scrubbed admin/auth actions in `0003_security_audit_log` (owner-only read API), and runs non-root (`USER shelfsense` `10001` / `USER node`) `read_only: true` + `cap_drop: ["ALL"]` containers with `no-new-privileges:true`, memory/PID limits, and loopback-only DB/API ports.
- **Legal review gate:** A printable entrance signage template (`deploy/shopper-notice-template.md`) carries a mandatory **"TEMPLATE — LEGAL REVIEW REQUIRED BEFORE STORE USE"** banner and requires qualified legal counsel sign-off before live use.

### Commercial IP & Licence Audit (`LICENSES.md`)
- **Permissive commercial stack only:** Core Python packages, React/TypeScript frontend, database drivers (`pg8000` BSD-3-Clause, `asyncpg` Apache-2.0 — zero LGPL `psycopg`), container images (`postgres:16-alpine`, `python:3.13-slim`, `node:22-alpine`, `caddy:2-alpine`), and AI models (`Megvii YOLOX-S` & `YOLOX-Tiny` Apache-2.0, in-repo `ByteTrack` MIT) use permissive licences. Standard `ultralytics` (`AGPL-3.0`) is blocked and verified absent by automated tests.
- **Optional walkthrough tooling & CVE audit:** Local demo recording uses `playwright-core` (`Apache-2.0`, dev-only) and optional narration uses `gTTS` (`MIT`, isolated via `uv run`). `certifi` (`MPL-2.0`, unmodified Mozilla CA bundle pulled transitively by `httpx`) is documented explicitly. Both `uvx pip-audit` (Python) and `npm audit --omit=dev` (frontend runtime bundle) report **`0` known vulnerabilities** (`5` dev-only advisories exist in `vitest`/`jsdom` test tooling and do not ship in the built app).

---

## 3. Measured CPU Performance & Clip Validation Results (vs. Pending Store Targets)

### Dev Host CPU Benchmark — Synthetic Frames (Measured 2026-12-29)
Host: Windows 11, Intel 12 logical CPUs (`Family 6 Model 186`), `15.65 GB` RAM, `onnxruntime 1.32.0`, `CPUExecutionProvider` (no GPU), 30 synthetic `1280×720` frames via `python -m vision.benchmark`:

| Model (Apache-2.0) | Input | Threads | P50 Latency | P95 Latency | Measured Throughput | Peak RAM |
|---|---|---:|---:|---:|---:|---:|
| `YOLOX-Tiny` (default) | 416×416 | 1 | `64.52 ms` | `76.16 ms` | `15.32 FPS` | `113.7 MB` |
| `YOLOX-Tiny` (default) | 416×416 | 2 | `36.27 ms` | `53.12 ms` | `25.02 FPS` | `114.2 MB` |
| `YOLOX-Tiny` (default) | 416×416 | 4 | `34.61 ms` | `42.61 ms` | **`28.54 FPS`** | `114.2 MB` |
| `YOLOX-S` (baseline) | 640×640 | 4 | `123.60 ms` | `154.23 ms` | **`7.99 FPS`** | `164.3 MB` |

### Open Sample-Footage Technical Validation (`store-aisle-detection.mp4`, `CC-BY-4.0`)
Source: `intel-iot-devkit/sample-videos` (`store-aisle-detection.mp4`, `720×404`, `59.94 FPS`, `3,921` frames, `65.42s`, `9.21 MB`, strictly gitignored in `local_clips/`). This validates real-pixel runtime speed and end-to-end event/alert plumbing — it is **distinct from physical in-store pilot accuracy**.

| Model (Apache-2.0) | Input | Threads | P50 Latency | P95 Latency | Measured Throughput | Peak RAM |
|---|---|---:|---:|---:|---:|---:|
| `YOLOX-Tiny` (default) | 416×416 | 4 | `44.95 ms` | `49.35 ms` | **`22.82 FPS`** | `141.0 MB` |
| `YOLOX-S` (baseline) | 640×640 | 4 | `171.25 ms` | `219.92 ms` | `5.81 FPS` | `194.3 MB` |

**End-to-End Live Replay (`Pilot Sandbox Store`, `is_demo = false`, `YOLOX-Tiny` 4T @ `6 FPS` target + simulated stockout at `15s`):**

| Replay Metric | Observed Result |
|---|---|
| Worker replay speed / latency / RSS | `17.78 FPS` · `44.4 ms` P50 · `280.3 MB` RSS · `0` pending buffer |
| `visit_event` rows persisted | `8` (real walking shoppers crossing entrance line) |
| `dwell_event` rows persisted | `6` (right-aisle stops & dwell) |
| `shelf_observation` rows persisted | `7` (`full: 2`, `empty: 5`, unoccluded upper-right shelf) |
| Alerts & blurred crops | `1` open `shelf_empty` alert · `5` blurred PNG crops synced (`HTTP 200`, `0` duplicates) |

At the default `6 FPS` person-analysis rate, `YOLOX-Tiny` runs comfortably in real time on a single CPU stream. GPU acceleration (`CUDAExecutionProvider`) activates automatically if available.

### Technical Validation vs. In-Store Measurement Status

| Validation Tier | Source / Scope | Status | What It Proves (and Does Not Prove) |
|---|---|---|---|
| **1. Dev-host synthetic CPU benchmark** | 30 in-memory `1280×720` frames | **MEASURED** | Proves runtime speed & memory (`28.54 FPS`, `114.2 MB` RSS) on dev CPU. Does **not** measure real-store accuracy or multi-camera capacity. |
| **2. Open sample-footage validation** | `store-aisle-detection.mp4` (`CC-BY-4.0`) + simulated stockout | **MEASURED (Sample Clip)** | Proves real-pixel inference (`22.82 FPS`), tracking, line crossing (`8`), dwell (`6`), blurred alert crops, and idempotent ingest (`0` dupes). Does **not** prove store accuracy. |
| **3. Physical in-store pilot accuracy** | Consented store CCTV + hand-labelled `.gt.json` | **UNMEASURED** | Must measure Brief §12 goals on real angles before making accuracy or camera-count promises. |

**Initial Pilot Evaluation Goals (Project Brief §12 — targets to measure, not guarantees):**

| Metric | Initial Target | Measured Value |
|---|---|---|
| Visitor count error | `< 10%` | `UNMEASURED` |
| Empty-shelf event recall | `>= 90%` | `UNMEASURED` |
| Alert precision | `>= 80%` | `UNMEASURED` |
| Empty-shelf alert latency | `<= 5 minutes (300s)` | `UNMEASURED` |

> **Capacity discipline:** Do not promise a maximum camera count per store PC until `python -m vision.benchmark --clip <local_clip>` is measured on the target hardware with real camera resolutions and RTSP decoding overhead.

---

## 4. 5-Minute Live Console Walkthrough

**URLs:** `http://localhost:5173` (local dev HTTP) or `https://localhost:8443` (local TLS via Caddy `--profile tls`).  
**Demo accounts:** `owner@demo.shelfsense.local` (full control) / `staff@demo.shelfsense.local` (read-only setup/settings/promos; passwords in local `.env`).  
**Disclosure:** Point out the persistent **"SYNTHETIC DEMO MODE"** banner — all charts and recommendations reflect a deterministic 60-day synthetic dataset (`is_demo = true`, `Europe/Belgrade`), not a live store.

1. **Overview (0:00–0:45):** Sign in as `owner`. Show the **Live Camera Feeds** panel (`SYNTHETIC DEMO SIMULATION` on the Demo Store; live blurred supermarket stream, `HUD overlays` toggle, and Inspector Modal on **Pilot Sandbox Store**), `Europe/Belgrade` timezone badge, KPI totals, trend chart with **hatched `Unknown` gap overlay** (offline camera time is never plotted as zero), date filter, and **Export CSV**.
2. **Zones and heatmap (0:45–1:20):** Open **Zones**. Review the normalized polygon heatmap and stop/engaged dwell table (`>= 3s` stop, `>= 15s` engaged).
3. **Shelves and alerts (1:20–2:10):** Open **Shelves and alerts**. Highlight the live SSE status indicator, `FULL` / `LOW` / `EMPTY` / `UNKNOWN` shelf cards, blurred verification modal, and 1-click triage (`Acknowledge`, `Resolve`, `False Alarm`).
4. **Sales and attention (2:10–2:55):** Open **Sales**. Point out the **"Zone-level comparison, not an individual conversion rate"** banner. Upload a sample CSV and click **Validate (dry run)** to show row-level errors without DB writes, then demonstrate idempotent import and duplicate protection.
5. **Promotions (2:55–3:45):** Open **Promotions** → **Generate Suggestions**. Show all three explainable rule cards:
   - **`Party Snacks Shelf` (`Restock — do not promote`):** Frequent stockouts automatically **suppress** promotions.
   - **`Premium Coffee Shelf` (`Review price or promo`):** High dwell paired with low linked SKU sales.
   - **`Tuesday 14:00–16:00` (`Quiet hours offer`):** Recurring quiet open window (closed holidays excluded).  
   Show sample size, date window, mandatory disclaimer, and owner-only **Approve / Reject** controls with notes.
6. **Cameras and setup (3:45–4:25):** Open **Cameras and setup**. Show the interactive `[0..1]` zone drawing canvas (entrance line with inward arrow, aisle/shelf polygons) over a person-blurred frame and SKU linking (`is_primary`).
7. **Settings & RBAC (4:25–5:00):** Open **Settings**. Review retention days (`30`), dwell thresholds, alert snapshot blur toggle, holiday `closed_dates`, and the **Shopper Privacy Notice Template** (**Print Notice** / **Download `.md`**). Optionally sign in as `staff` to verify read-only protections.

---

## 5. Day-1 Physical Store Pilot & Legal Sign-Off Checklist

Full operational checklist: `PILOT_CHECKLIST.md`.

### Pre-Flight Legal, Security & Ops Gates
- [ ] **Legal counsel sign-off:** Counsel reviews and adapts `deploy/shopper-notice-template.md`; printed signage is posted visibly at every monitored entrance before connecting live cameras.
- [ ] **Secrets & HTTPS hardening:** Replace all `CHANGE_ME` values in store `.env`, supply RTSP passwords strictly via `CAM_*_CREDS` env vars, and set `COOKIE_SECURE=true` behind Caddy TLS.
- [ ] **Hardware, backup & retention checks:** Run `python -m vision.benchmark` on the store PC, verify Postgres `pg_dump` / restore, and confirm `python -m backend.services.retention --dry-run` exits `0`.

### Five Mandatory On-Site Physical Stress Tests (Project Brief §5)
1. **Crowds:** Overlapping shoppers crossing entrances and lingering in aisles — measure visitor count error vs. `< 10%` goal using `python -m vision.eval --md-out`.
2. **Poor lighting:** Glare, shadows, and evening dimming — confirm Shelf v1 avoids false `empty` alerts.
3. **Blocked views:** Shopper or cart lingering in front of a shelf — verify evaluation freezes up to `600s` and transitions to `UNKNOWN` (`camera_degraded`) past `600s` rather than false `empty`.
4. **Moved or bumped camera:** Slightly shift a test camera — confirm homography drift reports `UNKNOWN` (`camera_moved`) instead of false stockouts.
5. **Lost internet / API outage:** Disconnect backend or RTSP — confirm SQLite WAL replays buffered events with zero duplicates on recovery, RTSP backs off `1s..30s`, and `> 15s` disconnects emit `UNKNOWN` + `camera_offline` alert (never `0` visitors).

### Rollback Triggers & Shelf v1 vs. v2 Gate
- **Pause live worker immediately** if any unblurred image appears in `/data/media`, any secret appears in logs, or alert precision drops below `80%` over 3 pilot days (keep entrance counting active while adjusting affected shelf zones).
- After scoring real footage, decide whether **Shelf v1** (reference comparison) meets targets or whether to scope **Shelf v2** (small classifier trained on consented labelled crops).
