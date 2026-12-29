from __future__ import annotations

import asyncio
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.main import create_app
from backend.sse.hub import AlertSseHub


def test_sse_requires_authentication(clean_db: Session) -> None:
    client = TestClient(create_app())
    resp = client.get("/api/v1/alerts/stream")
    assert resp.status_code == 401


def test_sse_delivers_store_alert_and_isolates_other_store() -> None:
    async def _run() -> None:
        hub = AlertSseHub(max_queue_size=8)
        store_a = uuid4()
        store_b = uuid4()
        qa = hub.subscribe(store_a)
        qb = hub.subscribe(store_b)
        assert hub.subscriber_count(store_a) == 1
        assert hub.subscriber_count(store_b) == 1

        delivered = hub.publish(store_a, "alert_updated", {"id": "a1", "status": "open"})
        assert delivered == 1
        await asyncio.sleep(0)

        msg_a = qa.get_nowait()
        assert msg_a["event"] == "alert_updated"
        assert msg_a["data"]["id"] == "a1"
        assert qb.empty()

        hub.unsubscribe(store_a, qa)
        hub.unsubscribe(store_b, qb)
        assert hub.subscriber_count() == 0

    asyncio.run(_run())


def test_sse_disconnect_unregisters_subscriber_queue() -> None:
    async def _run() -> None:
        hub = AlertSseHub(max_queue_size=2)
        store_id = uuid4()
        q = hub.subscribe(store_id)
        assert hub.subscriber_count(store_id) == 1
        # Fill beyond max_queue_size to ensure oldest event is dropped safely
        hub.publish(store_id, "alert_updated", {"seq": 1})
        hub.publish(store_id, "alert_updated", {"seq": 2})
        hub.publish(store_id, "alert_updated", {"seq": 3})
        await asyncio.sleep(0)
        assert q.qsize() == 2
        assert q.get_nowait()["data"]["seq"] == 2
        assert q.get_nowait()["data"]["seq"] == 3

        hub.unsubscribe(store_id, q)
        assert hub.subscriber_count(store_id) == 0

    asyncio.run(_run())
