# ShelfSense — Store Pilot Preflight Checklist

**Release / Milestone:** M0–M7 MVP Pilot Readiness  
**Date:** 2026-12-29 | **Reviewer:** _[Owner Name]_ | **Legal Sign-Off:** _[Counsel Name / Pending]_

> **Honest Status Notice:** Software, automated privacy audits, retention purge, local TLS proxy, and synthetic benchmarks are verified. Physical on-site CCTV validation, real-store accuracy measurements, and legal counsel review of shopper signage remain **PENDING** prior to live-store go-live.

---

## 1. Pre-Pilot Software, Security & Licence Gates

- [x] Full `vision` unit/contract test suite passing (`pytest vision/tests -v`)
- [x] Full `backend` + `tests/integration` suite passing (including offline recovery, alert hysteresis, demo promotions, and privacy audit)
- [x] Frontend Vitest suite and production `vite build` passing
- [x] `npm --prefix frontend audit --omit=dev` reports **`0 vulnerabilities`** (5 dev-only advisories in `vitest`/`jsdom` documented in `README.md`)
- [x] `LICENSES.md` complete across Python, JS, ONNX weights, and Docker images (zero `AGPL`/`GPL`/`LGPL`/`ultralytics`)
- [x] `tests/integration/test_m7_privacy_audit.py` passing (zero tracked `.env`/`.mp4`/`.onnx`/`.db`, zero plaintext RTSP creds, mandatory blur coverage, all non-public routes authenticated)
- [ ] Replace every `CHANGE_ME` secret in store host `.env` (`POSTGRES_PASSWORD`, `SESSION_SECRET`, `INGEST_API_KEY`, per-camera `CAM_*_CREDS`)
- [ ] Set `COOKIE_SECURE=true` and `CORS_ORIGINS=https://<store-host>:8443` in store `.env` when running Caddy TLS

## 2. Legal, Privacy & Signage Gate (REQUIRED BEFORE REAL USE)

- [ ] Qualified legal counsel has reviewed and adapted [deploy/shopper-notice-template.md](deploy/shopper-notice-template.md) (controller entity, contact, retention days, local surveillance law, staff notice rules)
- [ ] Printed shopper notice signage posted visibly at every monitored store entrance (printable via **Settings → Print Notice**)
- [ ] Confirm `store.save_blurred_alert_snapshots` preference matches store privacy policy (ON with mandatory blur by default; toggle OFF in **Settings** if undesired)
- [ ] Confirm `store.event_retention_days` matches disclosed retention period (default `30` days)
- [ ] Staff briefed that ShelfSense measures anonymous counts and shelf availability only (no individual tracking or theft accusations)

## 3. Infrastructure, TLS, Backup & Retention Drills

- [x] `docker compose -f deploy/docker-compose.yml --env-file .env --profile tls --profile vision --profile retention config --quiet` exits `0`
- [x] Caddy local TLS reverse proxy verified (`https://localhost:8443` health + unbuffered SSE `flush_interval -1`)
- [x] Retention purge `--dry-run` verified against live Postgres container
- [ ] Start `--profile retention` daily loop (or host cron) on store PC and verify first scheduled run logs
- [ ] Execute Postgres `pg_dump` backup and test restore into a scratch DB (verify hourly aggregates & shelf references survive)
- [ ] Benchmark actual store host hardware with `python -m vision.benchmark --clip <local_clip>` before setting camera count (do not rely on dev-laptop numbers)

## 4. Mandatory On-Site Physical Stress Tests (Brief §5)

Run on consented local footage or during supervised store pre-opening hours, recording **measured** outcomes (never guesses):

- [ ] **Crowds:** Overlapping shoppers crossing entrance and lingering in aisles — measure visitor count error (initial goal: `< 10%`)
- [ ] **Poor lighting:** Glare, shadows, evening dimming — verify Shelf v1 does not emit false `empty` alerts; record lighting failures
- [ ] **Blocked views:** Shopper/cart lingering in front of shelf — confirm occlusion freeze up to `600s` and `UNKNOWN` + `camera_degraded` after `600s` (never false `empty`)
- [ ] **Moved / bumped camera:** Slightly rotate/shift test camera — confirm Shelf v1 homography drift marks `UNKNOWN` (`camera_moved`) instead of false alerts
- [ ] **Lost internet / API outage:** Disconnect backend for 2–5 minutes — confirm SQLite WAL offline buffer captures events and replays cleanly with zero duplicates upon reconnection; verify RTSP reconnect backoff (`1s..30s`) and `15s` offline grace -> `UNKNOWN` + `camera_offline` alert

## 5. Shelf Accuracy Decision Gate

- [ ] Measure **empty-shelf recall** (initial goal: `>= 90%`), **alert precision** (initial goal: `>= 80%`), and **alert latency** (initial goal: `<= 5 min`)
- [ ] Decide **keep Shelf v1** (reference-image comparison) vs. **scope Shelf v2** (small trained classifier on consented labelled crops)

## 6. Rollback Triggers & Procedure

**Trigger immediate rollback / pause live worker if:**
- Any unblurred image containing a person is detected in `/data/media`.
- Any secret or RTSP password appears in container logs.
- Repeated false `empty` alerts disrupt floor operations (`precision < 80%` over 3 pilot days) — pause alerts for affected zone and keep entrance counting active.
- Backend API `5xx` error rate persists `> 1%` or camera host RAM/CPU causes frame latency spikes affecting store operations.

**Rollback commands:**
```powershell
docker compose -f deploy/docker-compose.yml --env-file .env --profile vision stop vision
docker compose -f deploy/docker-compose.yml --env-file .env down
git checkout <previous-verified-tag-or-commit>
docker compose -f deploy/docker-compose.yml --env-file .env up -d --build
```
