from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_DIR = REPO_ROOT / "deploy"


def _parse_compose_services(compose_text: str) -> dict[str, str]:
    """Minimal stdlib YAML block splitter for top-level services in deploy/docker-compose.yml."""
    lines = compose_text.splitlines()
    in_services = False
    services: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line):
            break
        if not in_services:
            continue
        svc_match = re.match(r"^  ([a-zA-Z0-9_-]+):\s*$", line)
        if svc_match:
            current = svc_match.group(1)
            services[current] = []
        elif current is not None:
            services[current].append(line)
    return {k: "\n".join(v) for k, v in services.items()}


def _last_user_directive(dockerfile_text: str) -> str | None:
    users = re.findall(r"^\s*USER\s+(\S+)\s*$", dockerfile_text, flags=re.MULTILINE)
    return users[-1] if users else None


def test_dockerfiles_run_as_explicit_non_root_users() -> None:
    backend_df = (DEPLOY_DIR / "Dockerfile.backend").read_text(encoding="utf-8")
    vision_df = (DEPLOY_DIR / "Dockerfile.vision").read_text(encoding="utf-8")
    frontend_df = (DEPLOY_DIR / "Dockerfile.frontend").read_text(encoding="utf-8")

    for name, df in (("Dockerfile.backend", backend_df), ("Dockerfile.vision", vision_df)):
        assert "10001" in df and "shelfsense" in df, f"{name} must create explicit shelfsense UID/GID 10001"
        assert _last_user_directive(df) == "shelfsense", f"{name} final USER must be shelfsense"
        assert "chown -R 10001:10001" in df, f"{name} must chown writable dirs to 10001:10001"
        assert "/data/media" in df and "/data/buffer" in df, f"{name} must prepare /data/media and /data/buffer"

    assert _last_user_directive(frontend_df) == "node", "Dockerfile.frontend final USER must be node"
    assert "chown -R node:node /app/frontend" in frontend_df


def test_compose_services_enforce_no_new_privileges_and_resource_limits() -> None:
    compose = (DEPLOY_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    services = _parse_compose_services(compose)
    expected = {"postgres", "backend", "frontend", "caddy", "vision", "retention"}
    assert expected.issubset(services.keys()), f"Missing services: {expected - services.keys()}"

    for svc in sorted(expected):
        block = services[svc]
        assert "no-new-privileges:true" in block, f"{svc} missing security_opt no-new-privileges:true"
        assert re.search(r"^\s+mem_limit:\s+\S+", block, flags=re.MULTILINE), f"{svc} missing mem_limit"
        assert re.search(r"^\s+pids_limit:\s+\d+", block, flags=re.MULTILINE), f"{svc} missing pids_limit"


def test_compose_never_exposes_postgres_or_backend_on_lan() -> None:
    compose = (DEPLOY_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    services = _parse_compose_services(compose)

    for svc, port in (("postgres", "5432"), ("backend", "8000")):
        block = services[svc]
        port_lines = re.findall(r'^\s+-\s*"?([^"\n]+)"?\s*$', block, flags=re.MULTILINE)
        published = [p.strip() for p in port_lines if re.search(rf":{port}$", p.strip())]
        for mapping in published:
            assert mapping.startswith("127.0.0.1:"), (
                f"{svc} port {port} must be internal-only or bound to 127.0.0.1, got {mapping!r}"
            )


def test_vision_mounts_models_and_clips_read_only() -> None:
    compose = (DEPLOY_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    vision_block = _parse_compose_services(compose)["vision"]
    assert "../models:/app/models:ro" in vision_block
    assert "../local_clips:/app/local_clips:ro" in vision_block


def test_compose_drops_all_capabilities_and_enables_readonly_rootfs() -> None:
    compose = (DEPLOY_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    services = _parse_compose_services(compose)
    for svc in ("postgres", "backend", "frontend", "caddy", "vision", "retention"):
        block = services[svc]
        assert "cap_drop:" in block and "- ALL" in block, f"{svc} must drop ALL Linux capabilities"
    for svc in ("backend", "vision", "retention"):
        block = services[svc]
        assert re.search(r"^\s+read_only:\s+true\s*$", block, flags=re.MULTILINE), f"{svc} must set read_only: true"
        assert "/tmp:" in block, f"{svc} must mount a bounded tmpfs at /tmp"

