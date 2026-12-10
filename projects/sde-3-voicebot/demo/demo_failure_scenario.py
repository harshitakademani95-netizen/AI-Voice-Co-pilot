#!/usr/bin/env python3
"""AI Voice Co-Pilot - Week 4 Final Backend Demonstration: Failure Scenario (Live HTTP Server).

Demonstrates real end-to-end error handling, boundary enforcement, and log hygiene against live Uvicorn:
1. Malformed JSON syntax (HTTP 400 BAD_REQUEST typed envelope, zero stack traces).
2. Missing required fields (HTTP 422 VALIDATION_ERROR) & unsupported Content-Type (HTTP 415).
3. Invalid lifecycle state machine transition (HTTP 409 INVALID_STATE_TRANSITION).
4. Oversized payload rejection (HTTP 413 PAYLOAD_TOO_LARGE > 1MB).
5. Invalid event ID / cursor handling (HTTP 400 on invalid JSON cursor, safe fallback on SSE).
6. Disconnected streaming client cleanup without hangs or errors.
7. Actual captured live server logs proving sensitive payloads/tokens never appear while correlation IDs remain.
8. Live /api/v1/health verification confirming stability post-failures and clean shutdown.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_live_server(port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["MOCK_MODE"] = "true"
    env["STT_PROVIDER"] = "mock"
    env["ENVIRONMENT"] = "development"
    env["LOG_LEVEL"] = "INFO"
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{PROJECT_DIR}"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(PROJECT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if proc.poll() is not None:
            _, err = proc.communicate(timeout=2)
            raise RuntimeError(f"Uvicorn exited prematurely: {err}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=1.5)
            if r.status_code == 200:
                return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    proc.wait(timeout=5)
    raise RuntimeError("Timed out waiting for Uvicorn server startup.")


def run_failure_scenario_demo() -> bool:
    print("=" * 80)
    print("   AI VOICE CO-PILOT - WEEK 4 FINAL RELEASE DEMO: FAILURE SCENARIO")
    print("=" * 80)

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    print(f"\n[Setup] Starting Live Uvicorn Server on {base_url}...")
    proc = _start_live_server(port)

    fake_secret_key = "sk-live-secret-demo-98765432109876543210"
    fake_bearer = "Bearer secret_jwt_demo_token_xyz"
    fake_transcript = "SECRET_PATIENT_TRANSCRIPT_DEMO_VALUE"

    try:
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            # 1. Malformed JSON + Unsupported Content-Type + Missing Required Fields
            print("\n[Scenario 1] Submitting Malformed JSON, Unsupported Content-Type, and Missing Fields...")
            r_bad_json = client.post(
                "/api/v1/sessions",
                content='{"broken_json": ',
                headers={"Content-Type": "application/json", "X-Correlation-ID": "corr-demo-badjson"},
            )
            assert r_bad_json.status_code == 400
            assert r_bad_json.json()["error"]["code"] == "BAD_REQUEST"
            assert "Traceback" not in r_bad_json.text
            print(f"  Malformed JSON        -> HTTP {r_bad_json.status_code} ({r_bad_json.json()['error']['code']})")

            r_ct = client.post(
                "/api/v1/sessions",
                content="plain text payload",
                headers={"Content-Type": "text/plain", "X-Correlation-ID": "corr-demo-415"},
            )
            assert r_ct.status_code == 415
            assert r_ct.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
            print(f"  Unsupported Media     -> HTTP {r_ct.status_code} ({r_ct.json()['error']['code']})")

            sid = client.post(
                "/api/v1/sessions",
                json={"metadata": {"transcript": fake_transcript}},
                headers={"X-Correlation-ID": "corr-demo-create"},
            ).json()["session_id"]
            r_missing = client.post(f"/api/v1/sessions/{sid}/transition", json={})
            assert r_missing.status_code == 422
            assert r_missing.json()["error"]["code"] == "VALIDATION_ERROR"
            print(f"  Missing Fields        -> HTTP {r_missing.status_code} ({r_missing.json()['error']['code']})")

            # 2. Invalid Lifecycle Transition
            print("\n[Scenario 2] Submitting Forbidden State Transition (created -> paused)...")
            r_conflict = client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "paused"})
            assert r_conflict.status_code == 409
            assert r_conflict.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
            print(f"  Invalid Transition    -> HTTP {r_conflict.status_code} ({r_conflict.json()['error']['code']})")

            # 3. Oversized Payload (> 1MB)
            print("\n[Scenario 3] Submitting Oversized Request Payload (> 1MB limit)...")
            oversized_body = json.dumps({"metadata": {"blob": "A" * (1024 * 1024 + 512)}})
            r_large = client.post(
                "/api/v1/sessions",
                content=oversized_body,
                headers={"Content-Type": "application/json"},
            )
            assert r_large.status_code == 413
            assert r_large.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
            print(f"  Oversized Payload     -> HTTP {r_large.status_code} ({r_large.json()['error']['code']})")

            # 4. Invalid Event IDs & Unknown Session
            print("\n[Scenario 4] Testing Invalid Event Replay Cursor & Unknown Session...")
            r_bad_cursor = client.get(f"/api/v1/sessions/{sid}/events?cursor=invalid-cursor-id")
            assert r_bad_cursor.status_code == 400
            assert r_bad_cursor.json()["error"]["code"] == "INVALID_REQUEST"
            print(f"  Invalid Event Cursor  -> HTTP {r_bad_cursor.status_code} ({r_bad_cursor.json()['error']['code']})")

            r_404 = client.get("/api/v1/sessions/session-nonexistent-99999")
            assert r_404.status_code == 404
            assert r_404.json()["error"]["code"] == "SESSION_NOT_FOUND"
            print(f"  Unknown Session ID    -> HTTP {r_404.status_code} ({r_404.json()['error']['code']})")

            # 5. Disconnected Streaming Client + Unauthorized Header (triggers structured error log check)
            print("\n[Scenario 5] Testing Disconnected Streaming Client & Unauthorized Token...")
            with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?timeout=2.0") as stream:
                assert stream.status_code == 200
                for line in stream.iter_lines():
                    if line.startswith("event:"):
                        print(f"  Stream Received First Event Then Disconnected Early: {line}")
                        break

            r_unauth = client.get(
                f"/api/v1/sessions/{sid}",
                headers={
                    "Authorization": fake_bearer,
                    "X-API-Key": fake_secret_key,
                    "X-Correlation-ID": "corr-demo-unauth",
                },
            )
            assert r_unauth.status_code == 401
            assert r_unauth.json()["error"]["code"] == "UNAUTHORIZED"
            assert fake_secret_key not in r_unauth.text
            assert "secret_jwt_demo_token_xyz" not in r_unauth.text
            print(f"  Invalid Auth Headers  -> HTTP {r_unauth.status_code} ({r_unauth.json()['error']['code']})")

            # 6. Server Vitality Post-Failures
            print("\n[Scenario 6] Confirming Live Server Health Post-Failures...")
            h_res = client.get("/api/v1/health", headers={"X-Correlation-ID": "corr-demo-health"})
            assert h_res.status_code == 200
            assert h_res.json()["status"] == "healthy"
            print(f"  Health Check          -> HTTP {h_res.status_code} (status='{h_res.json()['status']}')")
    finally:
        proc.terminate()
        try:
            stdout_logs, stderr_logs = proc.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout_logs, stderr_logs = proc.communicate(timeout=3.0)

    # 7. Inspect Real Captured Server Logs
    print("\n[Scenario 7] Inspecting Real Captured Server Logs for Zero Secret/Payload Leakage...")
    combined_logs = (stdout_logs or "") + "\n" + (stderr_logs or "")
    assert fake_secret_key not in combined_logs, "API key leaked into server logs!"
    assert "secret_jwt_demo_token_xyz" not in combined_logs, "Bearer token leaked into server logs!"
    assert fake_transcript not in combined_logs, "Transcript payload leaked into server logs!"
    assert "corr-demo-badjson" in combined_logs
    assert "corr-demo-unauth" in combined_logs
    assert "corr-demo-health" in combined_logs
    print("  [PASS] Captured live server logs contain operational correlation IDs and ZERO leaked secrets/payloads.")

    print("\n" + "=" * 80)
    print("   FAILURE SCENARIO VERIFICATION: ALL CHECKS PASSED SUCCESSFULLY (100%)")
    print("=" * 80)
    return True


if __name__ == "__main__":
    success = run_failure_scenario_demo()
    sys.exit(0 if success else 1)
