"""Week 4 Phase 2: Concurrency and Session Isolation Verification Tests."""
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List

import pytest
from starlette.testclient import TestClient

from src.app import app
from src.repositories.session_repository import session_repository


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_ten_plus_concurrent_sessions_isolated_and_ordered(client: TestClient):
    """Verifies >=10 simultaneous sessions run isolated lifecycles, ordered events, and zero cross-leaks."""
    session_count = 12
    events_per_session = 5

    def create_and_run_session(worker_idx: int) -> Dict[str, object]:
        sub = TestClient(app)
        create_res = sub.post(
            "/api/v1/sessions",
            json={"metadata": {"worker": worker_idx}},
        )
        assert create_res.status_code == 201
        sid = create_res.json()["session_id"]

        assert sub.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"}).status_code == 200

        emitted_ids: List[str] = []
        for step in range(events_per_session):
            ev_res = sub.post(
                f"/api/v1/sessions/{sid}/events",
                json={
                    "event_type": "concurrent_turn",
                    "payload": {"worker": worker_idx, "step": step},
                },
            )
            assert ev_res.status_code == 201
            emitted_ids.append(ev_res.json()["event_id"])

        assert sub.post(f"/api/v1/sessions/{sid}/pause", json={"reason": f"pause-{worker_idx}"}).status_code == 200
        assert sub.post(f"/api/v1/sessions/{sid}/resume", json={"reason": f"resume-{worker_idx}"}).status_code == 200
        assert sub.post(f"/api/v1/sessions/{sid}/stop", json={"reason": f"stop-{worker_idx}"}).status_code == 200

        history_res = sub.get(f"/api/v1/sessions/{sid}/events?limit=100")
        assert history_res.status_code == 200
        return {
            "worker": worker_idx,
            "session_id": sid,
            "state": sub.get(f"/api/v1/sessions/{sid}").json()["state"],
            "events": history_res.json()["events"],
            "emitted_ids": emitted_ids,
        }

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(create_and_run_session, range(session_count), timeout=15))

    seen_session_ids = [r["session_id"] for r in results]
    assert len(seen_session_ids) == len(set(seen_session_ids)) == session_count

    for r in results:
        worker_idx = r["worker"]
        events = r["events"]
        assert r["state"] == "stopped"
        assert [e["sequence_number"] for e in events] == list(range(1, len(events) + 1))
        assert all(e["session_id"] == r["session_id"] for e in events)
        turn_events = [e for e in events if e["event_type"] == "concurrent_turn"]
        assert len(turn_events) == events_per_session
        assert [e["payload"]["step"] for e in turn_events] == list(range(events_per_session))
        assert all(e["payload"]["worker"] == worker_idx for e in turn_events)


def test_concurrent_session_creation_produces_unique_ids(client: TestClient):
    """Verifies concurrent session creation produces strictly unique IDs without collisions."""

    def create_one(_: int) -> str:
        sub = TestClient(app)
        res = sub.post("/api/v1/sessions")
        assert res.status_code == 201
        return res.json()["session_id"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        sids = list(pool.map(create_one, range(20), timeout=15))

    assert len(sids) == 20
    assert len(set(sids)) == 20


def test_concurrent_duplicate_idempotent_commands_no_duplicate_events(client: TestClient):
    """Verifies simultaneous identical idempotent commands never emit duplicate transitions or events."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    def post_idempotent_event(_: int):
        sub = TestClient(app)
        return sub.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "shared_turn", "payload": {"turn": 1}},
            headers={"Idempotency-Key": "concurrent-idem-event-1"},
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(post_idempotent_event, range(8), timeout=15))

    assert all(r.status_code == 201 for r in responses)
    returned_ids = {r.json()["event_id"] for r in responses}
    assert len(returned_ids) == 1

    all_events = client.get(f"/api/v1/sessions/{sid}/events?limit=100").json()["events"]
    assert sum(1 for e in all_events if e["event_type"] == "shared_turn") == 1
    assert [e["sequence_number"] for e in all_events] == list(range(1, len(all_events) + 1))

    # Concurrent repeated pause with same Idempotency-Key
    def post_idempotent_pause(_: int):
        sub = TestClient(app)
        return sub.post(
            f"/api/v1/sessions/{sid}/pause",
            json={"reason": "concurrent_pause"},
            headers={"Idempotency-Key": "concurrent-idem-pause-1"},
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        pause_responses = list(pool.map(post_idempotent_pause, range(6), timeout=15))

    assert all(r.status_code == 200 for r in pause_responses)
    assert all(r.json()["state"] == "paused" for r in pause_responses)
    assert len(session_repository.get(sid).events) == len(all_events) + 1


def test_sentinel_isolation_and_stopped_session_rejects_events_while_sibling_active(client: TestClient):
    """Verifies SENTINEL-<sid>-<idx> isolation across 10 sessions and post-stop rejection without halting siblings."""
    sids = []
    for _ in range(10):
        r = client.post("/api/v1/sessions")
        assert r.status_code == 201
        sid = r.json()["session_id"]
        client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})
        sids.append(sid)

    def emit_sentinels(sid: str):
        sub = TestClient(app)
        for n in range(1, 4):
            res = sub.post(
                f"/api/v1/sessions/{sid}/events",
                json={"event_type": "sentinel_turn", "payload": {"sentinel": f"SENTINEL-{sid}-{n}"}},
            )
            assert res.status_code == 201

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(emit_sentinels, sids, timeout=15))

    # Stop first session and verify it rejects further events while active siblings continue cleanly
    stopped_sid = sids[0]
    active_sid = sids[1]
    assert client.post(f"/api/v1/sessions/{stopped_sid}/stop", json={"reason": "done"}).status_code == 200

    rejected = client.post(
        f"/api/v1/sessions/{stopped_sid}/events",
        json={"event_type": "late_turn", "payload": {"sentinel": f"SENTINEL-{stopped_sid}-999"}},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    still_ok = client.post(
        f"/api/v1/sessions/{active_sid}/events",
        json={"event_type": "sentinel_turn", "payload": {"sentinel": f"SENTINEL-{active_sid}-4"}},
    )
    assert still_ok.status_code == 201

    for sid in sids:
        events = client.get(f"/api/v1/sessions/{sid}/events?limit=100").json()["events"]
        sentinels = [e["payload"]["sentinel"] for e in events if e["event_type"] == "sentinel_turn"]
        assert all(s.startswith(f"SENTINEL-{sid}-") for s in sentinels)
        other_sids = [o for o in sids if o != sid]
        assert all(o not in s for s in sentinels for o in other_sids)


def test_barrier_synchronized_concurrency_and_expired_session_isolation(client: TestClient):
    """Uses a deterministic Barrier(10) to prove lock safety, expired rejection (409), and clean teardown."""
    import threading
    from datetime import datetime, timedelta, timezone
    from src.config import settings

    barrier = threading.Barrier(10)
    expired_sid = client.post("/api/v1/sessions").json()["session_id"]
    with session_repository._lock:
        session_repository._sessions[expired_sid].updated_at = (
            datetime.now(timezone.utc) - timedelta(seconds=settings.session_ttl_seconds + 30)
        ).isoformat()

    def worker(idx: int) -> Dict[str, object]:
        sub = TestClient(app)
        barrier.wait(timeout=5.0)
        created = sub.post("/api/v1/sessions", json={"metadata": {"barrier_worker": idx}})
        assert created.status_code == 201
        sid = created.json()["session_id"]
        assert sub.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"}).status_code == 200
        ev = sub.post(
            f"/api/v1/sessions/{sid}/events",
            json={"event_type": "barrier_turn", "payload": {"sentinel": f"BARRIER-{sid}-{idx}"}},
        )
        assert ev.status_code == 201
        exp_reject = sub.post(
            f"/api/v1/sessions/{expired_sid}/events",
            json={"event_type": "late_turn", "payload": {"worker": idx}},
        )
        assert sub.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "barrier_done"}).status_code == 200
        return {
            "idx": idx,
            "sid": sid,
            "exp_status": exp_reject.status_code,
            "exp_code": exp_reject.json()["error"]["code"],
            "event_id": ev.json()["event_id"],
        }

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(worker, range(10), timeout=15))

    assert len({r["sid"] for r in results}) == 10
    assert all(r["exp_status"] == 409 and r["exp_code"] == "INVALID_STATE_TRANSITION" for r in results)

    removed = session_repository.cleanup_terminal_sessions()
    for r in results:
        assert r["sid"] in removed
        assert client.get(f"/api/v1/sessions/{r['sid']}").status_code == 404



