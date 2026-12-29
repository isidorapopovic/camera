# ShelfSense — Session Handoff (Pre-M0 / Spec Kit Complete)

> **Status:** Documentation & planning complete. **Milestone 0 has NOT started** (0/6 tasks executed; paused awaiting explicit user `"Go"` and answers to 4 blocking questions). Zero application code exists yet.

---

## 1. Current State Snapshot

### Completed
- **Full Spec Kit (16 markdown files):**
  - Root: `AGENTS.md`, `GLOSSARY.md`, `LICENSES.md`
  - Architecture & design specs: `specs/00-product-brief.md`, `specs/01-architecture.md`, `specs/02-domain-and-schema.md`, `specs/03-vision-interfaces.md`, `specs/04-analytics-and-promos.md`
  - Modular milestone specs: `specs/tasks/M0-vision-cli-spike.md` through `specs/tasks/M7-rtsp-privacy-pilot.md`
- **Host environment inspection:** completed (see Section 2).

### Not Started / Absent
- **Milestone 0 (`specs/tasks/M0-vision-cli-spike.md`):** 0/6 tasks implemented or checked off.
- **Application code & tests:** None. No `/vision`, `/backend`, `/frontend`, `/deploy`, or `/tests` directories exist.
- **Git & Python env:** No `.git` repo, no `.gitignore`, no `.venv`, no downloaded `.onnx` weights, no `pytest` run executed yet.
- **Untouched external folder:** `antigravity-skills/` remains in the workspace root (planned for `.gitignore` once `git init` runs).

---

## 2. Host Environment Verified

| Item | Observed Value |
|---|---|
| OS / Shell | Windows, PowerShell 5.1 |
| Python | `3.13.3` (`C:\Program Files\Python313\python.exe`, standard CPython `cp313`) |
| `uv` | Installed (`C:\Users\IsidoraPopovicLUKOWA\.local\bin\uv.exe`) |
| `git` | `2.47.0.windows.1` |
| GPU (`nvidia-smi`) | Not found → **CPU-only host** (`CPUExecutionProvider`; keep `CUDAExecutionProvider` fallback wired) |

---

## 3. Architectural & Domain Decisions Locked in Spec Kit

- **Resolved build order (`specs/01-architecture.md` §7):** **Milestone 0 (Vision CLI Feasibility Spike)** runs *before* Milestone 1 (DB, auth, dashboard), overriding Project Brief §13 per Technical Design §8.
- **Vision stack (`specs/03-vision-interfaces.md`, `LICENSES.md`):**
  - Default detector candidate: **`YOLOX-S` ONNX** (`Megvii-BaseDetection/YOLOX`, release `0.1.1rc0`, `yolox_s.onnx`, Apache-2.0) behind `@runtime_checkable` `Detector` Protocol (`RT-DETR-R18` Apache-2.0 swap candidate if crowd accuracy misses targets).
  - Blocked: `ultralytics` YOLOv8/v11/RT-DETR (`AGPL-3.0`).
  - Tracker recommendation: Lightweight in-repo **MIT ByteTrack** (`numpy` + `scipy` BSD-3-Clause) with zero ReID/appearance embeddings and ephemeral random `track_session_id` UUIDs.
  - Runtime: ONNX Runtime (`CUDAExecutionProvider` → `CPUExecutionProvider` fallback).
  - Sampling: `target_person_fps = 6.0` (5–10 configurable), `shelf_check_interval_sec = 45` (30–60 configurable); live RTSP bounded `Queue(maxsize=2)` drop-oldest; recorded MP4 deterministic `video_pts` pull with zero drops.
- **Backend, DB & transport (`specs/01-architecture.md`, `specs/02-domain-and-schema.md`):**
  - Single-host Docker Compose monolith: decoupled `/vision` worker → SQLite WAL offline buffer → idempotent `POST /api/v1/ingest/events` (+ `/api/v1/ingest/heartbeat`) → FastAPI → PostgreSQL → SSE `GET /api/v1/alerts/stream` → React TS dashboard behind Caddy local TLS.
  - Schema: **13 core domain tables** (`store`, `user`, `camera`, `zone`, `product`, `zone_product`, `visit_event`, `dwell_event`, `shelf_observation`, `alert`, `sales_transaction`, `sales_line`, `promotion_suggestion`) + 4 supporting/aggregate tables (`shelf_reference`, `sales_import_batch`, `hourly_store_metric`, `hourly_zone_metric`) + `user_session`.
  - Auth: `Argon2id` + `HttpOnly`/`SameSite=Lax` DB-backed cookie sessions (`owner`/`staff` RBAC); `INGEST_API_KEY` bearer token strictly for `/api/v1/ingest/*`.
  - Time & geometry: UTC `TIMESTAMPTZ` storage + `store.timezone` display; normalized `[0.0, 1.0]` zone polygons/lines.
- **Privacy & honesty guardrails (`AGENTS.md`, `specs/00-product-brief.md`):**
  - Local-only processing; no raw video saved by default; mandatory `PrivacyFilter.blur_persons` before writing any reference or alert image.
  - No facial recognition, biometrics, ReID, demographics, emotion, gaze, or theft accusations.
  - Unknown/offline/occluded/moved states emit `UNKNOWN` (never `0` visits or `EMPTY` shelf).
  - Measured facts only; all Brief §5 targets (`<10%` count error, `>=90%` empty-shelf recall, `>=80%` precision, `<=5 min` latency) are goals to measure, not guarantees.
  - Mandatory disclaimers for zone attention-vs-sales ("not an individual conversion rate") and promotions ("comparison period required").

---

## 4. How to Run the Stack Right Now

**No runnable application stack exists yet** (documentation-only phase). To inspect the Spec Kit and confirm local tooling in PowerShell:

```powershell
# Inspect workspace root and spec files
Get-ChildItem -Force -Path "c:\Users\IsidoraPopovicLUKOWA\Downloads\camera"
Get-ChildItem -Recurse -File -Path "c:\Users\IsidoraPopovicLUKOWA\Downloads\camera\specs" | Select-Object FullName, Length

# Confirm Python / uv / Git
python --version; where.exe uv; git --version
```

---

## 5. Open Questions, Pending Approvals & Unverified Items

### Blocking Questions for Milestone 0 (Await User Decision)
1. **Local test clip:** Is there a consented retail/shelf MP4 clip + `ground_truth.json` outside Git for M0? *(Default: run real `yolox_s.onnx` CPU benchmark on a locally generated synthetic video and report real-store accuracy as pending consented footage.)*
2. **Git setup:** Run `git init` at repo root (ignoring `antigravity-skills/`), commit Spec Kit on `main`, and build M0 on `milestone/m0-vision-spike`? *(Default: yes.)*
3. **ByteTrack implementation:** Lightweight in-repo MIT ByteTrack (`numpy` + `scipy`) vs. Roboflow `supervision` (MIT)? *(Default: in-repo MIT ByteTrack.)*
4. **Network downloads:** Confirm approval to install Python deps via `uv` and download `yolox_s.onnx` (~35 MB) into gitignored `models/yolox_s.onnx`.

### Unverified / Not Yet Checked
- Upstream `LICENSE` text and exact SHA-256 checksum for `yolox_s.onnx` (not downloaded yet; logged as `Planned — verify before install` in `LICENSES.md`).
- Python package versions/licences in `LICENSES.md` (`opencv-python-headless`, `onnxruntime`, `numpy`, `scipy`, `pydantic`, `psutil`, `pytest`, etc.).
- `psycopg` v3 dynamic `LGPL-3.0` acceptability (needed before **M1**, flagged `Needs review before install` in `LICENSES.md`).
- All runtime accuracy, FPS, latency, RAM, and camera-capacity numbers (zero code/benchmarks run yet).

### 7 Deferred Edge Cases (for M3–M6, `specs/04-analytics-and-promos.md` §6)
1. Multi-zone SKU sales attribution (`is_primary = TRUE` + shared badge vs. even split).
2. Sales CSV negative quantities (returns/refunds) and atomic vs. opt-in partial import.
3. Prolonged shelf occlusion (`> 600s`): keep counters frozen vs. reset after warning.
4. `false_alarm` cooldown scope (same severity vs. whole shelf) & duration (`7200s` vs. 24h).
5. Per-date holiday closed-day overrides for `store.open_hours_json`.
6. Dense-crowd spatial stitching aggressiveness (`4.0s`/`0.08` vs. `2.0s`/`0.06`).
7. Optional person-blurred alert snapshots: default `on` vs. `off`.

---

## 6. Exact Prompt to Start Milestone 0 Cleanly

Copy and paste into a fresh session (editing the 4 decision lines if you want to override defaults):

```text
Go — start **Milestone 0 (Vision CLI Feasibility Spike)** using `executing-plans`, `test-driven-development`, and `verification-before-completion`.

Read `AGENTS.md`, `SESSION_HANDOFF.md`, `LICENSES.md`, `specs/03-vision-interfaces.md`, `specs/04-analytics-and-promos.md`, and `specs/tasks/M0-vision-cli-spike.md`.

Decisions on the 4 M0 blocking questions:
1. Local test clip: [Use default: synthetic temp MP4 + real yolox_s.onnx CPU benchmark; mark real-store accuracy pending consented footage — OR paste local clip + ground_truth.json paths outside Git]
2. Git setup: Yes — run `git init`, add `antigravity-skills/` to `.gitignore`, commit the Spec Kit baseline on `main`, and work on branch `milestone/m0-vision-spike`.
3. ByteTrack: Yes — lightweight in-repo MIT ByteTrack (`numpy` + `scipy`, zero ReID/appearance embeddings, random ephemeral `track_session_id`).
4. Downloads: Yes — install Python dependencies via `uv` into `.venv` and download official Megvii `YOLOX-S` release `0.1.1rc0` `yolox_s.onnx` into gitignored `models/yolox_s.onnx`, logging its verified Apache-2.0 licence and SHA-256 in `LICENSES.md`.

Execute M0 Tasks 1–6 strictly RED -> GREEN TDD, run the full verification commands, update `specs/tasks/M0-vision-cli-spike.md` checkboxes with fresh observed outputs, and stop at the M0 Stop Gate for my approval. Do NOT start M1.
```
