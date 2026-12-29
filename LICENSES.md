# LICENSES.md — Commercial Licence Audit Register

ShelfSense requires permissive, commercially usable licences for **both source code and model weights**. No dependency or model weight may be installed or committed into the codebase until verified here.

## Licence Policy

- **Allowed (permissive commercial):** `Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PSF-2.0`, `PostgreSQL`, `MIT-0`, `0BSD`, `CC0-1.0`.
- **File-level exception noted:** `certifi` (`MPL-2.0` Mozilla CA certificate bundle, unmodified transitive dependency of `httpx`).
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
| `YOLOX-S` | Person detector (Milestone 0 baseline) | https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx | Apache-2.0 (verified `LICENSE`) | Apache-2.0 (Megvii official release `0.1.1rc0`) | `C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063` | `Approved` | 2026-12-29 | 35,858,002 B; ONNX input `[1,3,640,640]`, output `[1,8400,85]`; COCO-pretrained |
| `YOLOX-Tiny` | Fast CPU person detector (default worker model) | https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx | Apache-2.0 (verified `LICENSE`) | Apache-2.0 (Megvii official release `0.1.1rc0`) | `427CC366D34E27FF7A03E2899B5E3671425C262EA2291F88BB942BC1CC70B0F7` | `Approved` | 2026-12-29 | 20,219,662 B; ONNX input `[1,3,416,416]`, output `[1,3549,85]`; COCO-pretrained |
| `YOLOX-Nano` | Lightweight CPU person detector candidate | TBD (Megvii-BaseDetection/YOLOX) | Apache-2.0 (expected) | Verify release asset | TBD | `Planned — verify before install` | — | Lower accuracy than YOLOX-S; benchmark on target CPU |
| `RT-DETR-R18` / `RT-DETRv2-R18` | Crowd-accuracy swap candidate | TBD (PaddleDetection / HuggingFace PekingU) | Apache-2.0 (expected) | Verify model card | TBD | `Planned — verify before install` | — | Do **not** pull from `ultralytics` |
| `ByteTrack` (in-repo port) | Multi-object tracker | https://github.com/FoundationVision/ByteTrack (algorithm) | MIT (verified `LICENSE`) | N/A (algorithmic) | N/A | `Approved` | 2026-12-29 | Pure motion/IoU via `numpy` + `scipy`; zero ReID; ephemeral `track_session_id` |
| `ultralytics` (YOLOv8/v11) | Disallowed reference | https://github.com/ultralytics/ultralytics | AGPL-3.0 | AGPL-3.0 | N/A | `Blocked` | — | Excluded unless owner supplies commercial licence |

## 2. Core Python Dependencies (Vision & Backend — M7 Final Audit 2026-12-29)

| Package | Service | Licence | Version | Status | Verified Date | Notes |
|---|---|---|---|---|---|---|
| `opencv-python-headless` | `/vision`, `/backend` | Apache-2.0 | `5.1.0.95` | `Approved` | 2026-12-29 | Verified via wheel metadata; headless build |
| `onnxruntime` | `/vision` | MIT | `1.32.0` | `Approved` | 2026-12-29 | CPU default (`CPUExecutionProvider`); `onnxruntime-gpu` optional |
| `numpy` | `/vision` | BSD-3-Clause (plus 0BSD/MIT/CC0-1.0) | `2.6.0` | `Approved` | 2026-12-29 | Verified via wheel metadata |
| `scipy` | `/vision` | BSD-3-Clause (SciPy/Enthought) | `1.18.1` | `Approved` | 2026-12-29 | ByteTrack Hungarian assignment |
| `psutil` | `/vision` | BSD-3-Clause | `7.2.2` | `Approved` | 2026-12-29 | RSS RAM / CPU telemetry |
| `pydantic` | `/vision`, `/backend` | MIT | `2.14.4` | `Approved` | 2026-12-29 | `pydantic-core==2.50.5` MIT, `annotated-types==0.9.0` MIT, `typing-inspection==0.4.5` MIT |
| `flatbuffers` | `/vision` (trans.) | Apache-2.0 | `26.12.11` | `Approved` | 2026-12-29 | Transitive dep of `onnxruntime` |
| `protobuf` | `/vision` (trans.) | BSD-3-Clause | `7.37.1` | `Approved` | 2026-12-29 | Transitive dep of `onnxruntime` |
| `opentelemetry-api` | `/backend` (trans.) | Apache-2.0 | `1.46.2` | `Approved` | 2026-12-29 | Verified via `importlib.metadata` |
| `tzdata` | `/backend` (trans.) | Apache-2.0 | `2026.6` | `Approved` | 2026-12-29 | IANA timezone database for `ZoneInfo` |
| `python-dateutil` | `/backend` (trans.) | BSD-3-Clause | `4.0.0` | `Approved` | 2026-12-29 | Verified via `importlib.metadata` |
| `typing_extensions` | shared (trans.) | PSF-2.0 | `4.16.0` | `Approved` | 2026-12-29 | Verified via `importlib.metadata` |
| `fastapi` | `/backend` | MIT | `0.170.1` | `Approved` | 2026-12-29 | `starlette==1.11.2` BSD-3-Clause, `annotated-doc==0.0.7` MIT, `anyio==4.16.0` MIT |
| `uvicorn` | `/backend` | BSD-3-Clause | `0.58.0` | `Approved` | 2026-12-29 | `click==8.5.1` BSD-3-Clause, `h11==0.16.0` MIT |
| `sqlalchemy` | `/backend` | MIT | `2.1.10` | `Approved` | 2026-12-29 | Verified via wheel metadata |
| `alembic` | `/backend` | MIT | `1.20.1` | `Approved` | 2026-12-29 | `Mako==1.4.3` MIT, `MarkupSafe==3.0.4` BSD-3-Clause |
| `asyncpg` | `/backend` | Apache-2.0 | `0.32.0` | `Approved` | 2026-12-29 | Pure-permissive async Postgres driver (zero LGPL) |
| `pg8000` | `/backend` | BSD-3-Clause | `1.31.8` | `Approved` | 2026-12-29 | Pure-permissive sync Postgres driver (`scramp==1.5.0` MIT-0, `asn1crypto==1.5.1` MIT) |
| `pydantic-settings` | `/backend` | MIT | `2.16.4` | `Approved` | 2026-12-29 | `python-dotenv==1.2.5` BSD-3-Clause |
| `argon2-cffi` | `/backend` | MIT | `25.1.0` | `Approved` | 2026-12-29 | `argon2-cffi-bindings==26.2.0` MIT, `cffi==2.1.1` MIT-0, `pycparser==3.12` BSD-3-Clause |
| `httpx` | `/vision`, `/backend` (dev) | BSD-3-Clause | `0.29.0` | `Approved` | 2026-12-29 | `httpcore==1.0.9` BSD-3-Clause, `idna==3.22` BSD-3-Clause, `certifi==2026.11.20` MPL-2.0 (unmodified CA bundle) |
| `python-multipart` | `/backend` | Apache-2.0 | `0.0.37` | `Approved` | 2026-12-29 | Multipart still-frame snapshot & CSV uploads |
| `pytest` | dev/test | MIT | `9.2.0` | `Approved` | 2026-12-29 | `iniconfig==2.3.1` MIT, `pluggy==1.7.0` MIT, `colorama==0.4.6` BSD-3-Clause, `packaging==26.4` Apache-2.0/BSD-2-Clause, `Pygments==2.21.1` BSD-2-Clause |
| `pytest-asyncio` | dev/test | Apache-2.0 | `1.5.0` | `Approved` | 2026-12-29 | Dev/test async plugin |

## 3. Frontend & Container Infrastructure Dependencies

| Component | Service | Licence | Version | Status | Verified Date | Notes |
|---|---|---|---|---|---|---|
| `postgres` | `/deploy` | PostgreSQL License | `16-alpine` | `Approved` | 2026-12-29 | Database container image |
| `python` | `/deploy` | PSF-2.0 | `3.13-slim` | `Approved` | 2026-12-29 | Backend & vision worker base image |
| `node` | `/deploy` | MIT | `22-alpine` | `Approved` | 2026-12-29 | Frontend container image |
| `caddy` | `/deploy` (`tls` profile) | Apache-2.0 | `2-alpine` | `Approved` | 2026-12-29 | Local TLS reverse proxy (`flush_interval -1` for SSE) |
| `react` / `react-dom` | `/frontend` | MIT | `19.3.1` | `Approved` | 2026-12-29 | `npm audit --omit=dev`: `0` vulnerabilities |
| `typescript` | `/frontend` (dev) | Apache-2.0 | `5.9.3` | `Approved` | 2026-12-29 | Verified via `node_modules/*/package.json` |
| `vite` | `/frontend` (dev) | MIT | `6.4.6` | `Approved` | 2026-12-29 | `@vitejs/plugin-react` `4.7.0` MIT |
| `vitest` | `/frontend` (dev) | MIT | `3.2.7` | `Approved` | 2026-12-29 | `jsdom` `26.1.0` MIT, `@testing-library/*` MIT (dev-only advisories noted in `README.md`) |
| `playwright-core` | `/frontend` (dev) | Apache-2.0 | `1.66.1` | `Approved` | 2026-12-29 | Headless Edge walkthrough recorder (`scripts/record_walkthrough.mjs`); dev-only, excluded from runtime bundle |
| `gTTS` (isolated `uv run` tool) | `/scripts` (optional tool) | MIT | `2.5.4` | `Approved` | 2026-12-29 | Walkthrough narrator (`scripts/narrate_walkthrough.py`); deps `requests` (Apache-2.0), `click` (BSD-3-Clause); not installed in `backend`/`vision` |
| Built-in SVG charts (in-repo React + TS) | `/frontend` | MIT (in-repo) | N/A | `Approved` | 2026-12-29 | Zero-dependency responsive SVG trend charts & polygon heatmaps |
