# `local_clips/` — Stock & Store CCTV Evaluation Clips (Gitignored)

All `.mp4`, `.mkv`, `.avi`, `.mov` clips, blurred frame images (`.jpg`/`.png`), `.json` files, and evaluation reports inside `local_clips/` are ignored by `.gitignore`. Only this `README.md` is tracked.

**Privacy guardrail:** `python -m vision.clip_prep` runs `YoloxOnnxDetector` + `PersonBlurFilter` **fail-closed** before writing `<name>.grid_blurred.jpg` or `<name>.ref_full_blurred.png`.

---

## 5-Step PowerShell Cheatsheet

### 1. Prep the clip & generate the blurred `[0.0..1.0]` ruler grid
```powershell
.\.venv\Scripts\python.exe -m vision.clip_prep --clip local_clips/<name>.mp4 --frame-sec 0.0
```
Outputs (all gitignored):
- `<name>.grid_blurred.jpg` (`0.1` major / `0.05` minor ruler grid over the person-blurred frame)
- `<name>.ref_full_blurred.png` (clean person-blurred reference image)
- `<name>.zones.json`, `<name>.refs.json`, `<name>.gt.json` (starter schemas placed away from center watermarks)

### 2. Benchmark `yolox_tiny` vs `yolox_s` (4 CPU threads)
```powershell
.\.venv\Scripts\python.exe -m vision.benchmark --clip local_clips/<name>.mp4 --models models/yolox_tiny.onnx,models/yolox_s.onnx --threads 4 --runs 30 --out local_clips/benchmark_report_<name>.json
```

### 3. Label zones visually in the dashboard (optional) & fill manual `.gt.json`
- Open `http://localhost:5173` → **Cameras and setup**.
- Add a `file` camera with `source_ref`: `/app/local_clips/<name>.mp4` (mounted read-only in both `backend` and `vision` containers).
- Click **Capture Snapshot** (blurred automatically via fail-closed `YoloxOnnxDetector`) and draw your real entrance line + aisle/shelf polygons in the browser.
- Export those exact browser-drawn zones for CLI evaluation:
  ```powershell
  .\.venv\Scripts\python.exe -m vision.clip_prep --clip local_clips/<name>.mp4 --export-zones-from-camera <CAMERA_UUID>
  ```
- Fill in real manual counts/timestamps inside `local_clips/<name>.gt.json`.

### 4. Score accuracy with `vision.eval` (writes JSON + Markdown scorecard)
```powershell
.\.venv\Scripts\python.exe -m vision.eval --clip local_clips/<name>.mp4 --zones local_clips/<name>.zones.json --references local_clips/<name>.refs.json --ground-truth local_clips/<name>.gt.json --detector yolox_tiny_onnx --model-path models/yolox_tiny.onnx --intra-op-threads 4 --out local_clips/eval_report_<name>.json --md-out local_clips/pilot_report_<name>.md
```

### 5. Replay the clip live into the React dashboard
```powershell
# Host run (reads INGEST_API_KEY from env, maps /app/local_clips/... automatically)
.\.venv\Scripts\python.exe -m vision.worker --camera-id <CAMERA_UUID> --api-url http://127.0.0.1:8000 --model-path models/yolox_tiny.onnx --intra-op-threads 4

# Or Docker profile run
$env:VISION_CAMERA_ID="<CAMERA_UUID>"
docker compose -f deploy/docker-compose.yml --env-file .env --profile vision up vision
```
Events ingest idempotently into `/api/v1/ingest/events` with today's UTC timestamp by default (pass `--clip-start-utc` to anchor elsewhere), updating **Overview**, **Zones**, and **Shelves and alerts** immediately.
