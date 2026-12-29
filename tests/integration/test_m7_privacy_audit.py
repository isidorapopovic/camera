from __future__ import annotations

import importlib.metadata as md
import re
import subprocess
from pathlib import Path

from fastapi.routing import APIRoute

from backend.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]
_RTSP_CREDS_RE = re.compile(r"rtsp://[^/\s:@\"']+:[^/\s@\"']+@")
_BANNED_IMPORT_RE = re.compile(
    r"^\s*(?:import|from)\s+(ultralytics|face_recognition|deepface|insightface|fer|mediapipe)\b",
    re.MULTILINE,
)
_PUBLIC_PATHS = frozenset({"/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/logout"})
_ALLOWED_AUTH_DEPS = frozenset({"get_current_user", "require_ingest_key", "_checker"})


def _tracked_files() -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def test_no_forbidden_media_or_secret_files_tracked_in_git() -> None:
    forbidden_suffixes = (".mp4", ".mkv", ".avi", ".onnx", ".pt", ".pth", ".db", ".sqlite", ".sqlite3")
    bad: list[str] = []
    for rel in _tracked_files():
        lower = rel.lower()
        name = Path(rel).name.lower()
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            bad.append(rel)
        elif lower.endswith(forbidden_suffixes):
            bad.append(rel)
    assert bad == [], f"Forbidden files tracked in Git: {bad}"


def test_no_plaintext_rtsp_credentials_in_tracked_source() -> None:
    offenders: list[str] = []
    for rel in _tracked_files():
        if rel.startswith(("tests/", "backend/tests/", "vision/tests/", "specs/", "deploy/")):
            continue
        if not rel.endswith((".py", ".ts", ".tsx", ".js", ".yml", ".yaml", ".env.example")):
            continue
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        if _RTSP_CREDS_RE.search(text):
            offenders.append(rel)
    assert offenders == [], f"Plaintext RTSP credentials found in tracked source: {offenders}"


def test_no_agpl_or_biometric_libraries_imported_or_installed() -> None:
    banned_pkgs = {"ultralytics", "face-recognition", "deepface", "insightface", "psycopg", "psycopg2", "psycopg2-binary"}
    installed = {(d.metadata.get("Name") or "").lower() for d in md.distributions()}
    present = sorted(installed & banned_pkgs)
    assert present == [], f"Blocked/LGPL/biometric packages installed: {present}"

    offenders: list[str] = []
    for rel in _tracked_files():
        if not rel.endswith(".py") or rel.startswith(("tests/", "backend/tests/", "vision/tests/")):
            continue
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        if _BANNED_IMPORT_RE.search(text):
            offenders.append(rel)
    assert offenders == [], f"Blocked or biometric imports found: {offenders}"


def test_all_image_disk_writes_pass_through_person_blur() -> None:
    # Audit production Python modules that encode images for disk persistence.
    image_writers = [
        REPO_ROOT / "backend/src/backend/services/media.py",
        REPO_ROOT / "vision/src/vision/worker.py",
    ]
    for path in image_writers:
        text = path.read_text(encoding="utf-8")
        assert "imencode" in text
        assert "blur_persons" in text or "default_blur_persons" in text, (
            f"{path} encodes images without invoking person blur filter"
        )


def _iter_api_routes(routes, prefix: str = "") -> list[tuple[str, APIRoute]]:
    """Recursively unwrap FastAPI 0.170+ _IncludedRouter wrappers to inspect real APIRoutes."""
    discovered: list[tuple[str, APIRoute]] = []
    for route in routes:
        if isinstance(route, APIRoute):
            discovered.append((prefix + route.path, route))
        elif hasattr(route, "original_router"):
            ctx_prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
            discovered.extend(_iter_api_routes(route.original_router.routes, prefix + ctx_prefix))
    return discovered


def test_all_non_public_api_routes_require_auth_or_ingest_key() -> None:
    unprotected: list[str] = []
    checked_count = 0
    for full_path, route in _iter_api_routes(app.routes):
        if not full_path.startswith("/api/v1") or full_path in _PUBLIC_PATHS:
            continue
        checked_count += 1

        dep_names: set[str] = set()
        stack = list(route.dependant.dependencies)
        while stack:
            dep = stack.pop()
            call = dep.call
            if call is not None:
                dep_names.add(getattr(call, "__name__", ""))
            stack.extend(dep.dependencies)

        if not (dep_names & _ALLOWED_AUTH_DEPS):
            unprotected.append(f"{sorted(route.methods)} {full_path} (deps={sorted(dep_names)})")

    assert checked_count >= 40, f"Expected >=40 non-public /api/v1 routes checked, got {checked_count}"
    assert unprotected == [], f"Unprotected non-public API routes detected: {unprotected}"
