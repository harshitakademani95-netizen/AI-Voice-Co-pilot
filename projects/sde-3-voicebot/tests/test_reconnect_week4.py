"""Week 4 Phase 4: SSE Reconnection, Replay Ordering, Replay-to-Live and Resource Cleanup Tests."""
import json
import threading
from typing import List

import pytest
from starlette.testclient import TestClient

from src.app import app
from src.repositories.session_repository import session_repository


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _parse_sse_frames(lines: List[str]) -> List[dict]:
    frames = []
    cur: dict = {}
    for raw in lines:
        if raw.startswith("id:"):
            cur["id"] = raw.split(":", 1)[1].strip()
        elif raw.startswith("event:"):
            cur["event"] = raw.split(":", 1)[1].strip()
        elif raw.startswith("data:"):
            cur["data"] = json.loads(raw.split(":", 1)[1].strip())
        elif raw == "" and cur:
            frames.append(cur)
            cur = {}
    if cur:
        frames.append(cur)
    return frames


def test_sse_replay_to_live_transition_multiple_reconnects_and_isolation(client: TestClient):
    """Verifies disconnect -> Last-Event-ID replay -> live transition -> second reconnect -> stop cleanup."""
    sid_main = client.post("/api/v1/sessions").json()["session_id"]
    sid_other = client.post("/api/v1/sessions").json()["session_id"]

    client.post(f"/api/v1/sessions/{sid_main}/transition", json={"to_state": "active"})
    client.post(f"/api/v1/sessions/{sid_other}/transition", json={"to_state": "active"})

    ev1 = client.post(f"/api/v1/sessions/{sid_main}/events", json={"event_type": "msg", "payload": {"n": 1}}).json()

    # Initial connection reads replay_only snapshot
    with client.stream("GET", f"/api/v1/sessions/{sid_main}/events/stream?replay_only=true") as s0:
        assert s0.status_code == 200
        frames0 = _parse_sse_frames(list(s0.iter_lines()))
    assert [f["id"] for f in frames0][-1] == ev1["event_id"]

    # Disconnect window #1: emit ev2 on main AND noisy event on sid_other
    ev2 = client.post(f"/api/v1/sessions/{sid_main}/events", json={"event_type": "msg", "payload": {"n": 2}}).json()
    client.post(f"/api/v1/sessions/{sid_other}/events", json={"event_type": "other_noise", "payload": {"n": 999}})

    # Reconnect #1 with Last-Event-ID=ev1 AND transition into live event ev3
    replay_seen = threading.Event()

    def send_live_ev3():
        if replay_seen.wait(timeout=5.0):
            sub = TestClient(app)
            sub.post(f"/api/v1/sessions/{sid_main}/events", json={"event_type": "msg_live", "payload": {"n": 3}})

    t = threading.Thread(target=send_live_ev3, daemon=True)
    t.start()

    live_frames = []
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid_main}/events/stream?limit=2&timeout=5.0",
        headers={"Last-Event-ID": ev1["event_id"]},
    ) as s1:
        assert s1.status_code == 200
        buf: List[str] = []
        for line in s1.iter_lines():
            buf.append(line)
            if line == "" and any(b.startswith("id:") for b in buf):
                parsed = _parse_sse_frames(buf)
                if parsed:
                    live_frames.append(parsed[-1])
                    buf = []
                    if live_frames[-1]["id"] == ev2["event_id"]:
                        replay_seen.set()
                    if len(live_frames) >= 2:
                        break
    t.join(timeout=5.0)

    assert len(live_frames) == 2
    assert live_frames[0]["id"] == ev2["event_id"]
    assert live_frames[1]["event"] == "msg_live"
    assert all(f["event"] != "other_noise" for f in live_frames)

    # Stop session -> reconnect #2 after ev3 gets stop event and terminates cleanly
    stop_res = client.post(f"/api/v1/sessions/{sid_main}/stop", json={"reason": "finished"})
    assert stop_res.status_code == 200
    ev3_id = live_frames[1]["id"]

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid_main}/events/stream",
        headers={"Last-Event-ID": ev3_id},
    ) as s2:
        assert s2.status_code == 200
        frames2 = _parse_sse_frames(list(s2.iter_lines()))

    assert any(f["event"] == "session_stopped" for f in frames2)
    assert len(session_repository._listeners.get(sid_main, set())) == 0


def test_sse_unknown_last_event_id_and_post_expiry_reconnect(client: TestClient):
    """Verifies unknown Last-Event-ID safely falls back and expired session reconnect streams session_expired."""
    from datetime import datetime, timedelta, timezone
    from src.config import settings

    sid = client.post("/api/v1/sessions").json()["session_id"]
    ev = client.post(f"/api/v1/sessions/{sid}/events", json={"event_type": "ping", "payload": {"k": 1}}).json()

    # Unknown Last-Event-ID safely falls back to replaying session history in monotonic order
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "evt-does-not-exist"},
    ) as s_unknown:
        assert s_unknown.status_code == 200
        frames = _parse_sse_frames(list(s_unknown.iter_lines()))
    assert any(f["id"] == ev["event_id"] for f in frames)
    seqs = [f["data"]["sequence_number"] for f in frames]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))

    # Malformed Last-Event-ID falls back safely without 500 error; out-of-range numeric ID replays nothing
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "bad-id-!!@@##"},
    ) as s_bad:
        assert s_bad.status_code == 200
        bad_frames = _parse_sse_frames(list(s_bad.iter_lines()))
    assert any(f["id"] == ev["event_id"] for f in bad_frames)

    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": "999999"},
    ) as s_future:
        assert s_future.status_code == 200
        assert _parse_sse_frames(list(s_future.iter_lines())) == []

    # Force TTL expiration and reconnect
    with session_repository._lock:
        session_repository._sessions[sid].updated_at = (
            datetime.now(timezone.utc) - timedelta(seconds=settings.session_ttl_seconds + 60)
        ).isoformat()

    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream") as s_exp:
        assert s_exp.status_code == 200
        exp_frames = _parse_sse_frames(list(s_exp.iter_lines()))
    assert any(f["event"] == "session_expired" for f in exp_frames)
    assert len(session_repository._listeners.get(sid, set())) == 0

