# AI Voicebot SDE-3 Operational Runbook

## Table of Contents
1. [Project Prerequisites](#1-project-prerequisites)
2. [Environment Setup](#2-environment-setup)
3. [Dependency Installation](#3-dependency-installation)
4. [Environment Variable Configuration](#4-environment-variable-configuration)
5. [Configuration Validation](#5-configuration-validation)
6. [Mock-Mode Setup](#6-mock-mode-setup)
7. [Backend Startup](#7-backend-startup)
8. [Health-Check Verification](#8-health-check-verification)
9. [Session Creation](#9-session-creation)
10. [Session Lifecycle Operations](#10-session-lifecycle-operations)
11. [Event Streaming](#11-event-streaming)
12. [Event Replay and Reconnect](#12-event-replay-and-reconnect)
13. [Running the Complete Test Suite](#13-running-the-complete-test-suite)
14. [Troubleshooting Common Startup Failures](#14-troubleshooting-common-startup-failures)
15. [Troubleshooting Configuration Errors](#15-troubleshooting-configuration-errors)
16. [Troubleshooting Streaming and Reconnect Issues](#16-troubleshooting-streaming-and-reconnect-issues)
17. [Log Inspection and Sensitive-Data Precautions](#17-log-inspection-and-sensitive-data-precautions)
18. [Shutdown and Cleanup](#18-shutdown-and-cleanup)
19. [Known Limitations](#19-known-limitations)

---

## 1. Project Prerequisites

- **Python Runtime:** Python **3.10** through **3.13** (verified on Python 3.13.14).
- **Git:** Git 2.30+ on system `PATH`.
- **Operating System:** Windows 10/11, Ubuntu Linux 22.04+, or macOS 13+.
- **Network:** Local loopback (`127.0.0.1`). Outbound internet access is only required if enabling cloud STT (`STT_PROVIDER=deepgram`).
- **Project Directory:** All backend commands operate from `projects/sde-3-voicebot/`.

---

## 2. Environment Setup

From `projects/sde-3-voicebot/`:

```powershell
# Windows PowerShell
cd projects/sde-3-voicebot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

```bash
# Linux / macOS
cd projects/sde-3-voicebot
python3 -m venv .venv
source .venv/bin/activate
```

---

## 3. Dependency Installation

All runtime and test dependencies are declared in `requirements.txt` and `pyproject.toml`.

```bash
cd projects/sde-3-voicebot
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

Core packages installed: `pydantic>=2,<3`, `fastapi>=0.110.0,<1.0.0`, `uvicorn>=0.30.0,<1.0.0`, `httpx>=0.27.0`, `pytest>=8.0.0`.

---

## 4. Environment Variable Configuration

Set environment variables in your shell or `.env` inside `projects/sde-3-voicebot/`:

| Variable | Type | Default | Operational Impact |
| :--- | :--- | :--- | :--- |
| `MOCK_MODE` | Boolean | `true` | Enables deterministic local fake providers (no external API keys needed). |
| `HOST` | String | `127.0.0.1` | Bind host for Uvicorn. |
| `PORT` | Integer | `8000` | Listen port (`1–65535`). |
| `ENVIRONMENT` | String | `development` | One of `development`, `testing`, `staging`, `production`. |
| `LOG_LEVEL` | String | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `MAX_PAYLOAD_SIZE_BYTES` | Integer | `1048576` (1MB) | Maximum request body size before HTTP 413 `PAYLOAD_TOO_LARGE`. |
| `MAX_AUDIO_BYTES` | Integer | `1000000` (1MB) | Maximum raw decoded audio bytes per request. |
| `MAX_CHUNKS_PER_REQUEST` | Integer | `500` | Maximum audio chunks allowed per ingestion call. |
| `SESSION_TTL_SECONDS` | Integer | `3600` | Idle session expiry timeout in seconds. |
| `STT_PROVIDER` | String | `mock` | Speech-to-text provider (`mock` or `deepgram`). |
| `DEEPGRAM_API_KEY` | String | `None` | Required when `STT_PROVIDER=deepgram`. |
| `STREAM_TIMEOUT_SECONDS` | Float | `30.0` | Idle SSE disconnect timeout in seconds. |
| `BACKEND_API_KEY` | String | `None` | Optional auth secret for `X-API-Key` / `Bearer` validation; required in `mock_mode=false` if no LLM/STT keys exist. |

---

## 5. Configuration Validation

The application performs fail-fast startup validation via `validate_configuration(settings)` inside `create_app()`. You can validate configuration explicitly before starting the server:

```bash
cd projects/sde-3-voicebot
python -c "from src.config import settings, validate_configuration; validate_configuration(settings); print('Config OK:', settings.environment, 'mock_mode=', settings.mock_mode)"
```

Validation enforces:
- `1 <= PORT <= 65535`
- `MAX_PAYLOAD_SIZE_BYTES > 0`, `MAX_AUDIO_BYTES > 0`, `MAX_CHUNKS_PER_REQUEST > 0`, `SESSION_TTL_SECONDS > 0`
- `ENVIRONMENT` in `{development, testing, staging, production}`
- `LOG_LEVEL` in `{DEBUG, INFO, WARNING, ERROR, CRITICAL}`
- `STT_PROVIDER` in `{mock, deepgram}` (requires `DEEPGRAM_API_KEY` when `deepgram`)
- At least one credential (`OPENAI_API_KEY`, `DEEPGRAM_API_KEY`, `ANTHROPIC_API_KEY`, or `BACKEND_API_KEY`) when `MOCK_MODE=false`

---

## 6. Mock-Mode Setup

Safe mock defaults require zero external API keys:

```powershell
$env:MOCK_MODE="true"
$env:STT_PROVIDER="mock"
$env:ENVIRONMENT="development"
```

In mock mode:
- `DeterministicFakeTranscriber` handles STT requests deterministically.
- `RealReasoningEngine` / `MockReasoningEngine` runs locally with synthetic context fixtures.
- Category C/D sensitive tools (`move_files`, `controlled_file_ops`) execute in a safe non-destructive sandbox requiring human approval tokens.

---

## 7. Backend Startup

From `projects/sde-3-voicebot/`:

```bash
python -m uvicorn src.app:app --host 127.0.0.1 --port 8000
```

Or on Windows using the bundled batch script inside `projects/sde-3-voicebot/`:

```cmd
.\start_server.bat
```

Once running:
- **Interactive Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc Reference:** `http://127.0.0.1:8000/redoc`
- **OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`
- **Web Dashboard:** `http://127.0.0.1:8000/ui/`

---

## 8. Health-Check Verification

```bash
# Liveness probe
curl -s http://127.0.0.1:8000/api/v1/health

# Readiness probe (checks repository + audio, transcription, reasoning, workflow subsystems)
curl -s http://127.0.0.1:8000/api/v1/ready
```

PowerShell equivalent:
```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod http://127.0.0.1:8000/api/v1/ready
```

Expected status: HTTP `200 OK` with `"status": "healthy"` and `"status": "ready"`.

---

## 9. Session Creation

```bash
curl -X POST http://127.0.0.1:8000/api/v1/sessions \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: init-sess-001" \
  -d '{"metadata": {"client": "ops-cli", "user": "operator"}}'
```

Returns HTTP `201 Created` with `session_id`, `state: "created"`, `expires_at`, and initial `session_created` event (`sequence_number: 1`). Repeating with the same `Idempotency-Key` and body returns the exact cached response; reusing the key with a modified body returns HTTP `409 IDEMPOTENCY_CONFLICT`.

---

## 10. Session Lifecycle Operations

Permitted transitions follow the state machine in `InMemorySessionRepository.ALLOWED_TRANSITIONS`:
`created -> active -> paused -> active -> stopping -> completed` (or `stopped`, `failed`, `expired`).

```bash
# Activate session
curl -X POST http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/transition \
  -H "Content-Type: application/json" \
  -d '{"to_state": "active", "reason": "call_started"}'

# Pause / Resume / Stop
curl -X POST http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/pause -H "Content-Type: application/json" -d '{"reason": "mute"}'
curl -X POST http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/resume -H "Content-Type: application/json" -d '{"reason": "unmute"}'
curl -X POST http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/stop -H "Content-Type: application/json" -d '{"reason": "completed"}'
```

Illegal transitions (e.g. `created -> paused` or transitioning out of terminal states) return HTTP `409 INVALID_STATE_TRANSITION` in the typed `ErrorResponse` envelope.

---

## 11. Event Streaming

Connect via Server-Sent Events (SSE):

```bash
# Stream with explicit timeout and event cap (safe non-hanging parameters)
curl -N -H "Accept: text/event-stream" \
  "http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/events/stream?timeout=10&limit=50"

# Or via content negotiation on /events
curl -N -H "Accept: text/event-stream" \
  "http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/events?timeout=10"
```

Streams automatically close when:
1. A terminal event (`session_stopped`, `session_completed`, `session_failed`, `session_expired`) is emitted.
2. `limit` / `max_events` is reached.
3. Idle duration reaches `timeout` / `STREAM_TIMEOUT_SECONDS`.
4. `replay_only=true` finishes replaying stored events.
5. Client disconnects (`request.is_disconnected()`).

---

## 12. Event Replay and Reconnect

On disconnect, record the last received `id:` (`event_id`) and pass it on reconnect:

```bash
# Reconnect using standard Last-Event-ID header (replays missed events strictly in order)
curl -N -H "Accept: text/event-stream" -H "Last-Event-ID: <LAST_EVENT_ID>" \
  "http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/events/stream?replay_only=true"

# Or query JSON event history after a cursor
curl -s "http://127.0.0.1:8000/api/v1/sessions/<SESSION_ID>/events?cursor=<LAST_EVENT_ID>&limit=100"
```

Cursor contracts:
- `Last-Event-ID: 0` or `cursor=0`: replays all events from the beginning.
- Valid `event_id` or integer `sequence_number`: replays strictly events occurring *after* that position.
- Unknown non-numeric `Last-Event-ID` on SSE `/events/stream`: safely falls back to replaying stored session events without dropping the connection.
- Unknown non-numeric `cursor` on JSON `GET /events`: returns HTTP `400 INVALID_REQUEST` typed error envelope.

---

## 13. Running the Complete Test Suite

Run from `projects/sde-3-voicebot/`:

```bash
# Full test suite (Weeks 1-4)
python -m pytest tests -v

# Targeted Week 4 hardening & coverage tests
python -m pytest tests/test_week4_hardening.py tests/test_week4_comprehensive_coverage.py -v

# Standard library unittest fallback runner (for W3 suite checks)
python run_tests.py
```

Also verify the reproducible demos:

```bash
python demo/demo_normal_scenario.py
python demo/demo_failure_scenario.py
```

---

## 14. Troubleshooting Common Startup Failures

- **`[Errno 10048] Address already in use` on port 8000:**
  - *Cause:* An existing Uvicorn or Python server instance is still bound to `127.0.0.1:8000`.
  - *Resolution (Windows):* `netstat -ano | findstr :8000`, then `taskkill /F /PID <PID>` or start with `--port 8001`.
- **`ModuleNotFoundError: No module named 'src'` or `'voice_stt'`:**
  - *Cause:* Command executed from repository root instead of `projects/sde-3-voicebot/`, or `PYTHONPATH` missing `src`.
  - *Resolution:* `cd projects/sde-3-voicebot` or pass `--app-dir projects/sde-3-voicebot` to `uvicorn`.
- **`Starlette` / `FastAPI` import errors:**
  - *Resolution:* Install full runtime requirements via `pip install -r requirements.txt`.

---

## 15. Troubleshooting Configuration Errors

- **`ValueError: Invalid PORT / MAX_PAYLOAD_SIZE_BYTES / SESSION_TTL_SECONDS`:**
  - Ensure numeric env vars are positive integers (`PORT` within `1–65535`).
- **`ValueError: Invalid MOCK_MODE`:**
  - Boolean env vars accept only `true`, `false`, `1`, `0`, `yes`, `no`.
- **`ValueError: Production credentials missing` (`MOCK_MODE=false`):**
  - Provide at least one credential (`BACKEND_API_KEY`, `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY`) or keep `MOCK_MODE=true`.
- **`ValueError: DEEPGRAM_API_KEY is required when STT_PROVIDER=deepgram`:**
  - Set `DEEPGRAM_API_KEY` or switch back to `STT_PROVIDER=mock`.

---

## 16. Troubleshooting Streaming and Reconnect Issues

- **SSE stream does not terminate during automated testing:**
  - Pass `?replay_only=true`, `?limit=N`, or `?timeout=0.5`, or set `STREAM_TIMEOUT_SECONDS=1` in environment.
- **SSE reconnect receives duplicate or out-of-order events:**
  - Confirm the client sends the exact `id:` (`event_id`) or `sequence_number` from the last received frame in `Last-Event-ID`. `subscribe_with_history()` atomically locks registration + history snapshot and deduplicates `sent_event_ids`.
- **`HTTP 409 INVALID_STATE_TRANSITION` when publishing events to an inactive/stopped session:**
  - Sessions in terminal states (`stopped`, `completed`, `failed`, `expired`) reject new events. Create a new session.

---

## 17. Log Inspection and Sensitive-Data Precautions

- **Trace Identifiers Preserved:** Inspect logs using `correlation_id` and `request_id` (emitted as structured JSON on `backend.structured` and returned in response headers `X-Correlation-ID` / `X-Request-ID`).
- **Automated Redaction:** `SensitiveDataFilter`, `RedactingFormatter`, and `redact_sensitive_data()` automatically scrub:
  - Audio payloads (`audio`, `audio_base64`, `data:audio/...;base64,...`)
  - Transcripts (`transcript`, `full_transcript`)
  - Screen captures (`screen`, `screen_base64`, `screenshot`)
  - Credentials (`Authorization: Bearer ...`, `X-API-Key`, `api_key`, `password`, `secret`, `token`)
- **Precaution:** Never log raw `await request.body()` directly in custom handlers; always pass contextual error details through `redact_sensitive_data()`.

---

## 18. Shutdown and Cleanup

- **Server Shutdown:** Send `Ctrl+C` (`SIGINT`) or `SIGTERM` to `uvicorn`. All SSE generators exit via `CancelledError` / `finally` blocks, unregistering listener queues from `session_repository`.
- **In-Memory Session Cleanup:** Call `session_repository.cleanup_terminal_sessions()` (or `gateway_service.cleanup_session_resources()`) to purge `completed`, `stopped`, `failed`, and `expired` sessions along with their transcription accumulators while keeping active sessions intact.

---

## 19. Known Limitations

See [`docs/KNOWN_LIMITATIONS.md`](KNOWN_LIMITATIONS.md) for full details:
1. **In-Memory Persistence:** Restarting the server clears sessions, events, and approvals (single-node memory store).
2. **External STT Connectivity:** `STT_PROVIDER=deepgram` requires network access and a valid API key; offline environments should use default `STT_PROVIDER=mock`.
3. **Payload & Audio Bounds:** Requests > `1MB` (`MAX_PAYLOAD_SIZE_BYTES`) are rejected early with HTTP `413`; validated encodings are PCM (`LINEAR16`, `pcm_s16le`, `pcm_u8`, `pcm_s32le`).
4. **Sandboxed Tool Execution:** Sensitive file operations (`move_files`, `controlled_file_ops`) run in safe deterministic sandbox mode rather than mutating host OS files.
5. **Clean-Clone Verification:** Automated clean-clone script (`scripts/verify_clean_clone.py`) validates setup, tests, and live HTTP server probes cleanly locally; remote network clones require GitHub access.
