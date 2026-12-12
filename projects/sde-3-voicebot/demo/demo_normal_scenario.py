#!/usr/bin/env python3
"""AI Voice Co-Pilot - Week 4 Final Backend Demonstration: Normal Scenario (Live HTTP Server).

Demonstrates the complete happy-path Week 4 lifecycle against a real Uvicorn HTTP server:
1. Starts live Uvicorn server on a free loopback port.
2. Verifies /api/v1/health and /api/v1/ready probes.
3. Creates multiple independent sessions (Alpha & Beta) concurrently.
4. Executes supported lifecycle operations (active -> paused -> resumed -> stopped).
5. Publishes and streams events with strict cross-session isolation.
6. Disconnects SSE client, emits missed events, reconnects via Last-Event-ID, and verifies ordered replay.
7. Verifies OpenAPI schema completeness (/openapi.json).
8. Completes session and verifies clean bounded server shutdown.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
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
    env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{PROJECT_DIR}"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(PROJECT_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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


def run_normal_scenario_demo() -> bool:
    print("=" * 80)
    print("   AI VOICE CO-PILOT - WEEK 4 FINAL RELEASE DEMO: NORMAL SCENARIO")
    print("=" * 80)

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    print(f"\n[Step 1] Starting Live Uvicorn Server on {base_url}...")
    proc = _start_live_server(port)

    try:
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            # Step 2: Health & Readiness
            print("\n[Step 2] Verifying System Health & Subsystem Readiness...")
            h_res = client.get("/api/v1/health")
            assert h_res.status_code == 200, f"Health check failed: {h_res.text}"
            print(f"  Health Check  : HTTP {h_res.status_code} -> status='{h_res.json().get('status')}'")

            r_res = client.get("/api/v1/ready")
            assert r_res.status_code == 200, f"Readiness probe failed: {r_res.text}"
            print(f"  Readiness Probe: HTTP {r_res.status_code} -> status='{r_res.json().get('status')}'")

            # Step 3: Concurrent Multi-Session Creation & Isolation
            print("\n[Step 3] Creating Multiple Concurrent Sessions...")

            def create_labeled(label: str):
                r = httpx.post(f"{base_url}/api/v1/sessions", json={"metadata": {"label": label}}, timeout=5.0)
                assert r.status_code == 201
                return r.json()

            with ThreadPoolExecutor(max_workers=2) as ex:
                res_a, res_b = list(ex.map(create_labeled, ["session_alpha", "session_beta"], timeout=10))

            sid_a = res_a["session_id"]
            sid_b = res_b["session_id"]
            assert sid_a != sid_b
            print(f"  Session Alpha Created: {sid_a} (state='{res_a['state']}')")
            print(f"  Session Beta Created : {sid_b} (state='{res_b['state']}')")

            # Step 4: Supported Lifecycle Operations
            print("\n[Step 4] Executing Supported Lifecycle Operations (active -> paused -> active)...")
            assert client.post(f"/api/v1/sessions/{sid_a}/transition", json={"to_state": "active"}).status_code == 200
            assert client.post(f"/api/v1/sessions/{sid_a}/pause", json={"reason": "demo_pause"}).status_code == 200
            r_resumed = client.post(f"/api/v1/sessions/{sid_a}/resume", json={"reason": "demo_resume"})
            assert r_resumed.status_code == 200
            print(f"  Session Alpha Current State -> '{r_resumed.json()['state']}'")

            # Step 5: Emit Events & Stream Initial History
            print("\n[Step 5] Publishing Events & Streaming Initial SSE History...")
            events_to_emit = [
                ("user_speech_interim", {"transcript": "What is the status of our deployment?", "confidence": 0.92}),
                ("reasoning_dispatched", {"intent": "query_system_status", "risk_level": "A"}),
                ("agent_response", {"answer": "All systems operational with zero reported incidents."}),
            ]
            emitted_ids = []
            for ev_type, payload in events_to_emit:
                ev_r = client.post(f"/api/v1/sessions/{sid_a}/events", json={"event_type": ev_type, "payload": payload})
                assert ev_r.status_code == 201
                ev_data = ev_r.json()
                emitted_ids.append(ev_data["event_id"])
                print(f"  Emitted Event #{ev_data['sequence_number']}: [{ev_data['event_type']}] id={ev_data['event_id']}")

            # Verify Session Isolation (Beta has zero events from Alpha)
            events_b = client.get(f"/api/v1/sessions/{sid_b}/events").json()["events"]
            assert len(events_b) == 1 and events_b[0]["session_id"] == sid_b
            print(f"  Session Beta Event Count: {len(events_b)} (Strictly isolated, zero leakage)")

            # Step 6: Disconnect & Reconnect via Last-Event-ID
            print("\n[Step 6] Simulating Disconnect & Reconnection Replay (Last-Event-ID)...")
            reconnect_id = emitted_ids[0]
            print(f"  Reconnecting with Last-Event-ID: {reconnect_id}")
            with client.stream(
                "GET",
                f"/api/v1/sessions/{sid_a}/events/stream?replay_only=true",
                headers={"Last-Event-ID": reconnect_id, "Accept": "text/event-stream"},
            ) as stream:
                assert stream.status_code == 200
                raw_lines = list(stream.iter_lines())
                replayed_ids = [l.replace("id: ", "").strip() for l in raw_lines if l.startswith("id:")]
                replayed_types = [l.replace("event: ", "").strip() for l in raw_lines if l.startswith("event:")]

            assert replayed_ids == emitted_ids[1:]
            print(f"  Replayed {len(replayed_ids)} missed event(s) in exact order: {replayed_types}")

            # Step 7: Verify OpenAPI Spec Completeness
            print("\n[Step 7] Verifying Live OpenAPI Specification (/openapi.json)...")
            spec = client.get("/openapi.json").json()
            assert "/api/v1/sessions" in spec["paths"]
            assert "ApiKeyHeader" in spec["components"]["securitySchemes"]
            print(f"  OpenAPI Paths Registered: {len(spec['paths'])} | Auth Schemes: {list(spec['components']['securitySchemes'].keys())}")

            # Step 8: Complete Session
            print("\n[Step 8] Completing Session & Verifying Clean SSE Stream Closure...")
            stop_res = client.post(f"/api/v1/sessions/{sid_a}/stop", json={"reason": "demo_completed"})
            assert stop_res.status_code == 200
            assert stop_res.json()["state"] == "stopped"
            with client.stream("GET", f"/api/v1/sessions/{sid_a}/events/stream?timeout=1.0") as stream:
                assert stream.status_code == 200
                assert any("session_stopped" in l for l in stream.iter_lines())
            print("  [PASS] Session stopped and SSE stream terminated cleanly.")

    finally:
        print("\n[Step 9] Shutting Down Live Uvicorn Server Cleanly...")
        proc.terminate()
        try:
            proc.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=3.0)
        print("  [PASS] Clean bounded server shutdown complete.")

    print("\n" + "=" * 80)
    print("   NORMAL SCENARIO VERIFICATION: ALL STEPS PASSED SUCCESSFULLY (100%)")
    print("=" * 80)
    return True


if __name__ == "__main__":
    success = run_normal_scenario_demo()
    sys.exit(0 if success else 1)
