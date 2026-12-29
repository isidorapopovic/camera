# ShelfSense — Agent Operating Instructions

ShelfSense is a local-only retail CCTV and shelf analytics MVP running on a single store computer (decoupled Python vision worker, FastAPI backend, PostgreSQL, React/TypeScript dashboard via Docker Compose).

## Milestone Loop (strict order)

1. **One milestone at a time.** Follow the Milestone 0 → Milestone 7 build order in `specs/01-architecture.md`. Start the next milestone only after explicit human approval of the current milestone.
2. **Plan before code.** At the start of each milestone, inspect the repository state, propose the milestone plan, and list open questions before writing implementation code.
3. **TDD first.** Invoke `test-driven-development` (`antigravity-skills/antigravity-skills/test-driven-development/SKILL.md`): write failing tests first, watch them go *red*, then write the minimal code to pass.
4. **Verify with fresh evidence.** Invoke `verification-before-completion` (`antigravity-skills/antigravity-skills/verification-before-completion/SKILL.md`): run the full relevant test/build commands, include the exact commands to run the milestone and the observed command output, and wait for human approval.
5. **Wrap and review cleanly.** Use `session-handoff` (`antigravity-skills/antigravity-skills/session-handoff/SKILL.md`) when wrapping up a session or clearing context. Use `brief` (`antigravity-skills/antigravity-skills/brief/SKILL.md`) before merging a milestone PR or branch.

## Honesty & Evidence

- **Measured facts only.** Report accuracy metrics, FPS, latency, CPU/RAM usage, and camera capacity strictly from fresh command output in the current session. Treat all numbers in `specs/00-product-brief.md` as evaluation targets to measure, not guarantees.
- **Label unfinished work explicitly.** Mark every mocked, stubbed, synthetic (`is_demo = true`), or incomplete component in code comments, UI banners, and milestone reports.

## Privacy & Security Guardrails

- **Local-only video processing.** Process streams on the store host and persist events and aggregate totals only; save raw video only when explicitly overridden for consented local testing outside Git.
- **Mandatory person-blurring.** Pass every saved shelf reference frame or alert snapshot through `PrivacyFilter.blur_persons` before writing it to disk.
- **Scope hard line.** Build anonymous counting, dwell, and shelf-state analytics only. Do **not** implement facial recognition, individual identification, biometric templates, age/gender/emotion inference, gaze tracking, or theft accusations.
- **Secrets via environment variables only.** Supply camera RTSP credentials, database passwords, session secrets, and `INGEST_API_KEY` via environment variables (see `.env.example`). Redact them from all code, commits, API responses, and structured logs.
- **Git hygiene.** Keep identifiable footage, unblurred frames, `.env`, and local SQLite buffers out of Git (enforce via `.gitignore`).

## Commercial Licence Gate (`LICENSES.md`)

- **Check before installing.** Before adding or upgrading any model weight, Python package, or frontend library, verify both the **code licence** and **model/weight licence**, then record the entry in `LICENSES.md`.
- **Allowlist:** `Apache-2.0`, `MIT`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `PSF-2.0`, `PostgreSQL`.
- **Blocklist:** `AGPL`, `GPL`, static `LGPL`, `SSPL`, or non-commercial research weights. Standard `ultralytics` YOLOv8/v11 packages are blocked unless written owner approval is logged in `LICENSES.md`.

## Context Pointers

Load only the document whose branch matches the task in front of you:

- **`GLOSSARY.md`** — before naming database tables, API fields, Python/TS types, or UI labels; use canonical terms and avoid listed aliases.
- **`LICENSES.md`** — before adding, pinning, or swapping any dependency, detector, tracker, or weight file.
- **`specs/00-product-brief.md`** — when checking MVP scope, non-goals, privacy/retention mandates, shopper notice requirements, or evaluation targets.
- **`specs/01-architecture.md`** — when scaffolding monorepo folders, editing service boundaries, Docker Compose, auth/SSE transport, health checks, or checking the Milestone 0 → 7 build order.
- **`specs/02-domain-and-schema.md`** — when authoring SQLAlchemy models, Alembic migrations, UTC/timezone conversions, normalized `[0..1]` geometry storage, retention purges, or ingestion payloads.
- **`specs/03-vision-interfaces.md`** — when implementing `VideoSource`/`Detector`/`Tracker`/`ShelfChecker`/`PrivacyFilter`/`EventBuffer`, sampling/queueing, ONNX Runtime execution, or the Milestone 0 CLI evaluation harness.
- **`specs/04-analytics-and-promos.md`** — when implementing line-crossing math, dwell stitching, Shelf v1 comparison/hysteresis, CSV sales import/deduplication, attention-vs-sales joins, or explainable promotion rules.
