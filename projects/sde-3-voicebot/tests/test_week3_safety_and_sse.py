"""Week 3 Backend Acceptance Tests: SSE Streaming, Replay, Reasoning, Audio, & Approval Safety."""
import base64
import json
from starlette.testclient import TestClient


def test_week3_health_and_session_lifecycle(client: TestClient):
    """Verifies FastAPI health and genuine session creation + transition."""
    h1 = client.get("/health")
    h2 = client.get("/api/v1/health")
    assert h1.status_code == 200
    assert h2.status_code == 200
    assert h1.json()["status"] == "healthy"

    created = client.post("/api/v1/sessions", json={"metadata": {"client": "w6-e2e"}})
    assert created.status_code == 201
    sid = created.json()["session_id"]

    active = client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})
    assert active.status_code == 200
    assert active.json()["state"] == "active"


def test_week3_sse_replay_cursor_and_no_duplicates(client: TestClient):
    """Verifies SSE session event delivery, replay via Last-Event-ID / cursor, and zero duplicates."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})
    evt1 = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": "voice_transcription", "payload": {"transcript": "first utterance"}},
    ).json()
    evt2 = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": "reasoning_step", "payload": {"summary": "analyzed error"}},
    ).json()
    evt3 = client.post(
        f"/api/v1/sessions/{sid}/events",
        json={"event_type": "tool_executed", "payload": {"tool_name": "read_file"}},
    ).json()

    # Replay after evt1 using Last-Event-ID header
    frames = []
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
        headers={"Last-Event-ID": evt1["event_id"]},
    ) as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("data: "):
                frames.append(json.loads(line[6:]))

    replayed_ids = [f["event_id"] for f in frames]
    assert replayed_ids == [evt2["event_id"], evt3["event_id"]]
    assert len(replayed_ids) == len(set(replayed_ids))

    # Also verify ?cursor= alias returns identical missed slice
    cursor_frames = []
    with client.stream(
        "GET",
        f"/api/v1/sessions/{sid}/events/stream?replay_only=true&cursor={evt2['event_id']}",
    ) as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("data: "):
                cursor_frames.append(json.loads(line[6:]))

    assert [f["event_id"] for f in cursor_frames] == [evt3["event_id"]]


def test_week3_voice_transcribe_audio_payload_and_stream_replay(client: TestClient):
    """Verifies /api/v1/voice/transcribe accepts real audio bytes and /voice/stream supports Last-Event-ID."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    sample_bytes = b"RIFFdemoaudio123456"
    b64 = base64.b64encode(sample_bytes).decode("ascii")
    res = client.post(
        "/api/v1/voice/transcribe",
        json={"session_id": sid, "audio_data": b64, "format": "pcm"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["audio_bytes_received"] == len(sample_bytes)
    assert body["is_final"] is True
    assert len(body["transcript"]) > 0

    # Verify voice_transcription persisted on session
    session_events = client.get(f"/api/v1/sessions/{sid}/events").json()["events"]
    assert any(e["event_type"] == "voice_transcription" for e in session_events)

    # Verify spoken_text paired with audio bytes runs through DeterministicFakeTranscriber
    spoken_res = client.post(
        "/api/v1/voice/transcribe",
        json={"session_id": sid, "audio_data": b64, "format": "webm", "spoken_text": "Explain this FastAPI startup error"},
    )
    assert spoken_res.status_code == 200
    spoken_body = spoken_res.json()
    assert spoken_body["transcript"] == "Explain this FastAPI startup error"
    assert spoken_body["audio_bytes_received"] == len(sample_bytes)

    # Verify /api/v1/voice/stream emits interim + final SSE events and supports last_event_id replay (Fixture B)
    voice_frames = []
    with client.stream("GET", f"/api/v1/voice/stream?fixture=B&speed=10&session_id={sid}") as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("data: "):
                voice_frames.append(json.loads(line[6:]))

    assert any(f.get("type") == "interim" for f in voice_frames)
    assert any(f.get("type") == "final" for f in voice_frames)
    assert voice_frames[-1]["type"] == "done"

    first_id = voice_frames[0].get("event_id")
    if first_id:
        resumed_frames = []
        with client.stream(
            "GET",
            f"/api/v1/voice/stream?fixture=B&speed=10&last_event_id={first_id}",
        ) as stream:
            for line in stream.iter_lines():
                if line.startswith("data: "):
                    resumed_frames.append(json.loads(line[6:]))
        assert all(f.get("event_id") != first_id for f in resumed_frames)


def test_week3_context_and_ai_chat_pipeline(client: TestClient):
    """Verifies /api/v1/context and /api/v1/ai/chat emit session events and gate sensitive actions."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    ctx_res = client.post(
        "/api/v1/context",
        json={"session_id": sid, "application": "VS Code", "user_query": "Explain this error"},
    )
    assert ctx_res.status_code == 200
    ctx_id = ctx_res.json()["context_id"]

    chat_res = client.post(
        "/api/v1/ai/chat",
        json={"session_id": sid, "message": "Move these files into archive", "context_id": ctx_id},
    )
    assert chat_res.status_code == 200
    chat_data = chat_res.json()
    assert chat_data["requires_approval"] is True
    assert chat_data["approval_id"].startswith("appr-")

    events = client.get(f"/api/v1/sessions/{sid}/events").json()["events"]
    event_types = [e["event_type"] for e in events]
    assert "context_captured" in event_types
    assert "reasoning_step" in event_types


def test_week3_approval_and_rejection_safety_invariants(client: TestClient):
    """Proves all Approval & Rejection safety invariants on backend endpoints."""
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"})

    # 1. Opening/creating approval does NOT trigger execution; pending approval is blocked
    appr1 = client.post(
        "/api/v1/approvals/request",
        json={"session_id": sid, "action_type": "write_file", "risk_level": "C", "parameters": {"file": "requirements.txt"}},
    ).json()
    assert appr1["status"] == "pending"
    assert appr1["executed"] is False

    pending_exec = client.post(
        "/api/v1/tools/execute",
        json={"session_id": sid, "tool_name": "write_file", "approval_id": appr1["approval_id"]},
    )
    assert pending_exec.status_code == 403

    # 2. Approved action follows authorized execution path once
    approve_res = client.post(f"/api/v1/approvals/{appr1['approval_id']}/approve", json={"user_id": "tester"})
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"

    exec_ok = client.post(
        "/api/v1/tools/execute",
        json={"session_id": sid, "tool_name": "write_file", "approval_id": appr1["approval_id"]},
    )
    assert exec_ok.status_code == 200
    assert exec_ok.json()["status"] == "completed"

    # 3. Duplicate execution with same approval_id is strictly prevented (409)
    dup_exec = client.post(
        "/api/v1/tools/execute",
        json={"session_id": sid, "tool_name": "write_file", "approval_id": appr1["approval_id"]},
    )
    assert dup_exec.status_code == 409

    # 4. Rejected actions NEVER execute and REMAIN rejected
    appr2 = client.post(
        "/api/v1/approvals/request",
        json={"session_id": sid, "action_type": "delete_files", "risk_level": "D"},
    ).json()

    rej_res = client.post(
        f"/api/v1/approvals/{appr2['approval_id']}/reject",
        json={"user_id": "tester", "reason": "Too risky"},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "rejected"

    # Attempting to approve after rejection fails (409)
    reapprove = client.post(f"/api/v1/approvals/{appr2['approval_id']}/approve")
    assert reapprove.status_code == 409

    # Attempting to execute rejected action fails (403)
    rej_exec = client.post(
        "/api/v1/tools/execute",
        json={"session_id": sid, "tool_name": "delete_files", "approval_id": appr2["approval_id"]},
    )
    assert rej_exec.status_code == 403

    # Reconnection / SSE replay preserves rejected status and never flips to approved
    reconnected_frames = []
    with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("data: "):
                reconnected_frames.append(json.loads(line[6:]))
    assert any(
        f.get("event_type") == "action_rejected" and f.get("payload", {}).get("approval_id") == appr2["approval_id"]
        for f in reconnected_frames
    )
    assert client.get(f"/api/v1/approvals/{appr2['approval_id']}").json()["status"] == "rejected"
    assert client.get(f"/api/v1/sessions/{sid}").json()["state"] == "active"

    # 5. Verify POST /api/v1/approvals alias and /audit endpoint returning approval, blocked attempt, and session events
    appr3 = client.post(
        "/api/v1/approvals",
        json={"session_id": sid, "action_type": "write_file", "risk_level": "C"},
    )
    assert appr3.status_code == 201
    audit_res = client.get(f"/api/v1/approvals/{appr2['approval_id']}/audit")
    assert audit_res.status_code == 200
    audit_body = audit_res.json()
    assert any(r["event"] == "approval_rejected" for r in audit_body["audit_records"])
    assert any(r["event"] == "tool_execution_blocked" for r in audit_body["audit_records"])
    assert any(e["event_type"] == "session_created" for e in audit_body["session_events"])
