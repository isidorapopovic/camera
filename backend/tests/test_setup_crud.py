from __future__ import annotations

import math
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Store, User
from backend.main import create_app


def _setup_two_stores(db: Session) -> tuple[dict, dict, dict]:
    s1 = Store(id=uuid4(), name="Store One", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=True)
    s2 = Store(id=uuid4(), name="Store Two", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=True)
    db.add_all([s1, s2])
    db.flush()
    o1 = User(id=uuid4(), store_id=s1.id, email="o1@test.local", password_hash=hash_password("Pass1!123"), role="owner", is_active=True)
    st1 = User(id=uuid4(), store_id=s1.id, email="st1@test.local", password_hash=hash_password("Pass1!123"), role="staff", is_active=True)
    o2 = User(id=uuid4(), store_id=s2.id, email="o2@test.local", password_hash=hash_password("Pass2!123"), role="owner", is_active=True)
    db.add_all([o1, st1, o2])
    db.commit()
    return (
        {"email": o1.email, "password": "Pass1!123", "store_id": str(s1.id)},
        {"email": st1.email, "password": "Pass1!123", "store_id": str(s1.id)},
        {"email": o2.email, "password": "Pass2!123", "store_id": str(s2.id)},
    )


def _login(client: TestClient, creds: dict) -> None:
    r = client.post("/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]})
    assert r.status_code == 200


def test_camera_rejects_rtsp_url_with_embedded_password(clean_db: Session) -> None:
    o1, _, _ = _setup_two_stores(clean_db)
    client = TestClient(create_app())
    _login(client, o1)

    bad = client.post(
        "/api/v1/cameras",
        json={
            "name": "Door Cam",
            "source_type": "rtsp",
            "source_ref": "rtsp://admin:TopSecret99@192.168.1.20:554/stream1",
            "credentials_env_key": "CAM_DOOR_CREDS",
        },
    )
    assert bad.status_code == 422
    assert "TopSecret99" not in bad.text

    good = client.post(
        "/api/v1/cameras",
        json={
            "name": "Door Cam",
            "source_type": "rtsp",
            "source_ref": "rtsp://192.168.1.20:554/stream1",
            "credentials_env_key": "CAM_DOOR_CREDS",
        },
    )
    assert good.status_code == 201
    assert good.json()["credentials_env_key"] == "CAM_DOOR_CREDS"


def test_zone_validation_normalizes_inward_vector_and_rejects_bad_geometry(clean_db: Session) -> None:
    o1, _, _ = _setup_two_stores(clean_db)
    client = TestClient(create_app())
    _login(client, o1)

    cam_id = client.post(
        "/api/v1/cameras",
        json={"name": "Cam 1", "source_type": "file", "source_ref": "local_clips/c1.mp4"},
    ).json()["id"]

    # Out of range coord
    assert (
        client.post(
            "/api/v1/zones",
            json={
                "camera_id": cam_id,
                "name": "oob",
                "zone_type": "aisle",
                "polygon_norm": [[0.1, 0.1], [1.2, 0.1], [0.5, 0.5]],
            },
        ).status_code
        == 422
    )
    # Entrance line missing inward_vector
    assert (
        client.post(
            "/api/v1/zones",
            json={
                "camera_id": cam_id,
                "name": "no_vec",
                "zone_type": "entrance_line",
                "polygon_norm": [[0.1, 0.5], [0.9, 0.5]],
            },
        ).status_code
        == 422
    )
    # Valid entrance line normalizes inward_vector to unit length
    ent = client.post(
        "/api/v1/zones",
        json={
            "camera_id": cam_id,
            "name": "main_ent",
            "zone_type": "entrance_line",
            "polygon_norm": [[0.1, 0.5], [0.9, 0.5]],
            "inward_vector": [0.0, 5.0],
        },
    )
    assert ent.status_code == 201
    vx, vy = ent.json()["inward_vector"]
    assert math.hypot(vx, vy) == 1.0


def test_staff_gets_403_and_cross_store_isolation_returns_404(clean_db: Session) -> None:
    o1, st1, o2 = _setup_two_stores(clean_db)
    c_o1, c_st1, c_o2 = TestClient(create_app()), TestClient(create_app()), TestClient(create_app())
    _login(c_o1, o1)
    _login(c_st1, st1)
    _login(c_o2, o2)

    cam = c_o1.post("/api/v1/cameras", json={"name": "C1", "source_type": "file", "source_ref": "a.mp4"})
    assert cam.status_code == 201
    cam_id = cam.json()["id"]

    # Staff read allowed, write forbidden
    assert c_st1.get("/api/v1/cameras").status_code == 200
    assert c_st1.post("/api/v1/cameras", json={"name": "X", "source_type": "file", "source_ref": "x.mp4"}).status_code == 403
    assert c_st1.post("/api/v1/products", json={"sku": "S1", "name": "P1", "category": "C"}).status_code == 403

    # Store 2 owner cannot read or delete Store 1's camera
    assert c_o2.get(f"/api/v1/cameras/{cam_id}").status_code == 404
    assert c_o2.delete(f"/api/v1/cameras/{cam_id}").status_code == 404


def test_zone_product_linking_and_worker_config_endpoint(clean_db: Session) -> None:
    o1, _, _ = _setup_two_stores(clean_db)
    client = TestClient(create_app())
    _login(client, o1)

    cam_id = client.post("/api/v1/cameras", json={"name": "C1", "source_type": "file", "source_ref": "a.mp4"}).json()["id"]
    zone_id = client.post(
        "/api/v1/zones",
        json={
            "camera_id": cam_id,
            "name": "Shelf A",
            "zone_type": "shelf",
            "polygon_norm": [[0.1, 0.2], [0.5, 0.2], [0.5, 0.6], [0.1, 0.6]],
        },
    ).json()["id"]
    p1 = client.post("/api/v1/products", json={"sku": "SKU-1", "name": "Coffee", "category": "Drinks"}).json()["id"]
    p2 = client.post("/api/v1/products", json={"sku": "SKU-2", "name": "Tea", "category": "Drinks"}).json()["id"]

    link = client.put(
        f"/api/v1/zones/{zone_id}/products",
        json=[{"product_id": p1, "is_primary": True}, {"product_id": p2, "is_primary": False}],
    )
    assert link.status_code == 200
    assert len(link.json()["products"]) == 2
    assert {p["product_id"]: p["is_primary"] for p in link.json()["products"]} == {p1: True, p2: False}

    # Worker config endpoint requires INGEST_API_KEY
    assert client.get(f"/api/v1/cameras/{cam_id}/config").status_code == 401
    cfg = client.get(
        f"/api/v1/cameras/{cam_id}/config",
        headers={"Authorization": f"Bearer {get_settings().ingest_api_key}"},
    )
    assert cfg.status_code == 200
    assert cfg.json()["camera"]["id"] == cam_id
    assert len(cfg.json()["zones"]) == 1
