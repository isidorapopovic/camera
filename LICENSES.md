# LICENSES.md — Commercial Licence Audit Register

ShelfSense requires permissive, commercially usable licences for **both source code and model weights**. No dependency or model weight may be installed or committed into the codebase until verified here.

## Licence Policy

- **Allowed (permissive commercial):** `Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PSF-2.0`, `PostgreSQL`.
- **Blocked (copyleft / restrictive / unverified):** `AGPL-3.0`, `GPL-2.0`, `GPL-3.0`, static `LGPL`, `SSPL`, `CC-BY-NC-*`, research-only weights, or missing licence metadata.
- **Explicitly blocked packages:** `ultralytics` (YOLOv8 / YOLOv11 / Ultralytics RT-DETR wrapper — `AGPL-3.0`) unless written commercial-licence approval is recorded by the project owner.

## Verification Checklist (Required Before Adding Any Model or Package)

1. Confirm the **source repository licence** (read the actual `LICENSE` file).
2. For ML models, confirm the **pretrained weight licence** separately (model card / release notes).
3. Check for **dataset or training-restriction clauses** that prohibit commercial use.
4. Record the exact download URL, version/commit, and **SHA-256 checksum** for downloaded weights.
5. Note any **NOTICE / attribution** obligations required for redistribution.
6. Set status to `Approved` only after all steps pass; update `Verified Date`.

---

## 1. ML Models & Pretrained Weights

| Model | Role | Source URL | Code Licence | Weight Licence | SHA-256 | Status | Verified Date | Notes |
|---|---|---|---|---|---|---|---|---|
| `YOLOX-S` | Person detector (Milestone 0 default candidate) | TBD (Megvii-BaseDetection/YOLOX) | Apache-2.0 (expected) | Verify release asset | TBD | `Planned — verify before install` | — | Export to ONNX; verify COCO weights commercial terms |
| `YOLOX-Nano` | Lightweight CPU person detector candidate | TBD (Megvii-BaseDetection/YOLOX) | Apache-2.0 (expected) | Verify release asset | TBD | `Planned — verify before install` | — | Lower accuracy than YOLOX-S; benchmark on target CPU |
| `RT-DETR-R18` / `RT-DETRv2-R18` | Crowd-accuracy swap candidate | TBD (PaddleDetection / HuggingFace PekingU) | Apache-2.0 (expected) | Verify model card | TBD | `Planned — verify before install` | — | Do **not** pull from `ultralytics` |
| `ByteTrack` | Multi-object tracker | TBD (standalone MIT impl) | MIT (expected) | N/A (algorithmic) | N/A | `Planned — verify before install` | — | Confirm no bundled AGPL detector code |
| `ultralytics` (YOLOv8/v11) | Disallowed reference | https://github.com/ultralytics/ultralytics | AGPL-3.0 | AGPL-3.0 | N/A | `Blocked` | — | Excluded unless owner supplies commercial licence |

## 2. Core Python Dependencies (Vision & Backend)

| Package | Service | Licence | Version | Status | Verified Date | Notes |
|---|---|---|---|---|---|---|
| `opencv-python-headless` | `/vision` | Apache-2.0 (expected) | TBD | `Planned — verify before install` | — | Check bundled wheel codecs (avoid GPL ffmpeg builds) |
| `onnxruntime` / `onnxruntime-gpu` | `/vision` | MIT (expected) | TBD | `Planned — verify before install` | — | CPU default, CUDA optional |
| `numpy` | `/vision` | BSD-3-Clause (expected) | TBD | `Planned — verify before install` | — | — |
| `scipy` | `/vision` | BSD-3-Clause (expected) | TBD | `Planned — verify before install` | — | ByteTrack Hungarian assignment |
| `psutil` | `/vision` | BSD-3-Clause (expected) | TBD | `Planned — verify before install` | — | RSS RAM / CPU telemetry |
| `pydantic` | `/vision`, `/backend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| `fastapi` | `/backend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| `uvicorn` | `/backend` | BSD-3-Clause (expected) | TBD | `Planned — verify before install` | — | — |
| `sqlalchemy` | `/backend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| `alembic` | `/backend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| `asyncpg` | `/backend` | Apache-2.0 (expected) | TBD | `Planned — verify before install` | — | Pure-permissive async Postgres driver (replaces LGPL `psycopg`) |
| `pg8000` | `/backend` | BSD-3-Clause (expected) | TBD | `Planned — verify before install` | — | Pure-permissive sync Postgres driver for Alembic (zero LGPL) |
| `argon2-cffi` | `/backend` | MIT (expected) | TBD | `Planned — verify before install` | — | Password hashing (`Argon2id`) |
| `pytest` | `/tests` | MIT (expected) | TBD | `Planned — verify before install` | — | Dev/test dependency |

## 3. Frontend & Infrastructure Dependencies

| Component | Service | Licence | Version | Status | Verified Date | Notes |
|---|---|---|---|---|---|---|
| `postgresql` | `/deploy` | PostgreSQL License | TBD | `Planned — verify before install` | — | Container image |
| `caddy` (or `nginx`) | `/deploy` | Apache-2.0 (Caddy) / BSD-2-Clause (Nginx) | TBD | `Planned — verify before install` | — | Local TLS reverse proxy |
| `react` | `/frontend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| `typescript` | `/frontend` | Apache-2.0 (expected) | TBD | `Planned — verify before install` | — | — |
| `vite` | `/frontend` | MIT (expected) | TBD | `Planned — verify before install` | — | Build tool |
| `tailwindcss` (optional) | `/frontend` | MIT (expected) | TBD | `Planned — verify before install` | — | — |
| Charting library (TBD) | `/frontend` | MIT / Apache-2.0 / BSD required | TBD | `TBD` | — | Select before Milestone 5 |
