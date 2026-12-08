#!/usr/bin/env python3
"""Unified Week 4 Release Demo: Normal Lifecycle, Failure Envelope & SSE Reconnect Replay."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_DIR / "src"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["MOCK_MODE"] = "true"
    env["STT_PROVIDER"] = "mock"
    env["ENVIRONMENT"] = "development"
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
            raise RuntimeError(f"Uvicorn failed to start: {err}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=1.5)
            if r.status_code == 200:
                return proc
        except Exception:
            time.sleep(0.2)
    proc.terminate()
    proc.wait(timeout=5)
    raise RuntimeError("Server startup timeout exceeded.")


def main() -> int:
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    print(f"[INFO] Starting Uvicorn on {base_url}")
    proc = _start_server(port)
    try:
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            # --- 1. NORMAL SCENARIO ---
            print("\n=== SCENARIO 1: NORMAL SESSION LIFECYCLE ===")
            s_res = client.post("/api/v1/sessions", json={"metadata": {"demo": "week4_release"}})
            assert s_res.status_code == 201
            sid = s_res.json()["session_id"]
            print(f"Created session: {sid} (state={s_res.json()['state']})")

            assert client.post(f"/api/v1/sessions/{sid}/transition", json={"to_state": "active"}).status_code == 200
            ev1 = client.post(
                f"/api/v1/sessions/{sid}/events",
                json={"event_type": "user_prompt", "payload": {"text": "Summarize build error"}},
            ).json()
            print(f"Recorded event #1: {ev1['event_id']} seq={ev1['sequence_number']}")

            assert client.post(f"/api/v1/sessions/{sid}/pause", json={"reason": "user_pause"}).json()["state"] == "paused"
            assert client.post(f"/api/v1/sessions/{sid}/resume", json={"reason": "user_resume"}).json()["state"] == "active"

            # --- 2. RECONNECT SCENARIO ---
            print("\n=== SCENARIO 2: SSE STREAM DISCONNECT & LAST-EVENT-ID REPLAY ===")
            with client.stream("GET", f"/api/v1/sessions/{sid}/events/stream?replay_only=true") as stream0:
                ids0 = [line.split(":", 1)[1].strip() for line in stream0.iter_lines() if line.startswith("id:")]
            last_id = ids0[-1]
            print(f"Client disconnected after last event ID: {last_id}")

            ev2 = client.post(
                f"/api/v1/sessions/{sid}/events",
                json={"event_type": "assistant_reply", "payload": {"step": 2}},
            ).json()
            ev3 = client.post(
                f"/api/v1/sessions/{sid}/events",
                json={"event_type": "assistant_done", "payload": {"step": 3}},
            ).json()

            with client.stream(
                "GET",
                f"/api/v1/sessions/{sid}/events/stream?replay_only=true",
                headers={"Last-Event-ID": last_id},
            ) as stream1:
                replayed = [line.split(":", 1)[1].strip() for line in stream1.iter_lines() if line.startswith("id:")]
            print(f"Reconnected with Last-Event-ID={last_id} -> replayed IDs: {replayed}")
            assert replayed == [ev2["event_id"], ev3["event_id"]]

            stopped = client.post(f"/api/v1/sessions/{sid}/stop", json={"reason": "demo_complete"})
            assert stopped.status_code == 200 and stopped.json()["state"] == "stopped"
            print(f"Stopped session cleanly: {sid}")

            # --- 3. FAILURE SCENARIO ---
            print("\n=== SCENARIO 3: MALFORMED REQUEST & TYPED ERROR ENVELOPE ===")
            bad_res = client.post(
                f"/api/v1/sessions/{sid}/events",
                content=b"{malformed-json",
                headers={"Content-Type": "application/json", "X-Correlation-ID": "corr-demo-fail-1"},
            )
            print(f"Malformed JSON HTTP Status: {bad_res.status_code}")
            print(f"Typed Error Envelope: {bad_res.json()}")
            assert bad_res.status_code == 400
            assert bad_res.json()["error"]["code"] == "BAD_REQUEST"
            assert "traceback" not in bad_res.text.lower()

        print("\n[PASS] Normal, Reconnect, and Failure demo scenarios verified end-to-end.")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())

