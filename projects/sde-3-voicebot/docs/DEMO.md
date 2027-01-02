# AI Voice Co-Pilot — Week 4 Release Demo Guide (`docs/DEMO.md`)

**Project directory:** `projects/sde-3-voicebot/`

## Quick Execution

From `projects/sde-3-voicebot/`:

```powershell
# PowerShell wrapper (Normal + Reconnect + Failure over live HTTP)
powershell -ExecutionPolicy Bypass -File scripts\demo.ps1

# Bash wrapper (Linux/macOS/Git Bash)
bash scripts/demo.sh

# Unified Python release demo against live Uvicorn HTTP server
python demo/demo_week4_release.py

# Dedicated deep normal lifecycle & concurrency demo
python demo/demo_normal_scenario.py

# Dedicated failure, boundary, & log-hygiene demo
python demo/demo_failure_scenario.py
```

## Scenarios Covered

### 1. Normal Scenario
1. Starts live Uvicorn on a free loopback port (`127.0.0.1:<port>`).
2. Calls `POST /api/v1/sessions` and transitions session to `active`.
3. Appends ordered events via `POST /api/v1/sessions/{session_id}/events`.
4. Executes `POST /pause`, `POST /resume`, and `POST /stop`.
5. Confirms final `stopped` state and clean shutdown.

### 2. Reconnect Scenario (`Last-Event-ID`)
1. Connects to `GET /api/v1/sessions/{session_id}/events/stream?replay_only=true` and records `last_id`.
2. Closes the SSE connection.
3. Emits two missed events (`ev2`, `ev3`) while disconnected.
4. Reconnects with `Last-Event-ID: <last_id>`.
5. Verifies exact ordered replay `[ev2, ev3]` with zero duplicates or gaps.

### 3. Live Pipeline & 10-Session Concurrency (`scripts/demo.ps1`, `scripts/demo.sh`, Dashboard)
1. Executes `POST /api/v1/pipeline/process` end-to-end with `prompt_version="v1.0.0"` and unique session IDs.
2. Launches **10 parallel worker sessions** (`0..9`), writes isolated `SENTINEL-<session_id>-<idx>` markers, verifies zero cross-session leakage, and stops every worker cleanly.

### 4. Failure Scenario
1. Sends malformed JSON (`{malformed-json`) with `Content-Type: application/json` and custom `X-Correlation-ID`.
2. Verifies HTTP `400` (`BAD_REQUEST`), typed `error` envelope (`code`, `message`, `message_safe_for_user`, `retryable`, `correlation_id`, `request_id`, `details_redacted`), and zero traceback/internal path exposure.
3. Extended error & boundary paths (422 validation, 415 unsupported media type, 409 invalid transition, 413 payload > 1 MB, secret log scrubbing) are verified in `demo/demo_failure_scenario.py`.

