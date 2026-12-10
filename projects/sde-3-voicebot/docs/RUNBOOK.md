# AI Voice Co-Pilot — Operational Runbook (`docs/RUNBOOK.md`)

**Project:** AI Voice Co-Pilot (`projects/sde-3-voicebot/`)  
**Service:** W5 Backend, Sessions, Gateways, SSE Streaming & Security

---

## 1. Project Prerequisites
- Python **3.10+** (verified on Python 3.13)
- `pip` and `venv` module (`python -m venv`)
- Windows PowerShell 5.1+ or POSIX Bash / Git
- No microphone driver, GPU, or paid cloud API key required in default `MOCK_MODE=true`.

---

## 2. Python and Dependency Installation
From `projects/sde-3-voicebot/`:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Declared packages in `requirements.txt`:
- `pydantic>=2,<3`
- `pytest>=8.0.0`
- `pytest-timeout>=2.3.1`
- `fastapi>=0.110.0,<1.0.0`
- `uvicorn>=0.30.0,<1.0.0`
- `httpx>=0.27.0`

---

## 3. Virtual-Environment Setup

### Windows PowerShell
```powershell
cd projects\sde-3-voicebot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Linux / macOS / Git Bash
```bash
cd projects/sde-3-voicebot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 4. Configuration and Environment Variables (`src/config.py`)

| Variable | Default | Validation / Constraints |
| :--- | :--- | :--- |
| `MOCK_MODE` | `true` | Boolean (`true/false/1/0/yes/no`). If `false`, requires one of `OPENAI_API_KEY`, `DEEPGRAM_API_KEY`, `ANTHROPIC_API_KEY`, or `BACKEND_API_KEY`. |
| `HOST` | `127.0.0.1` | Bind host for Uvicorn. |
| `PORT` | `8000` | Integer in `1..65535`. |
| `ENVIRONMENT` | `development` | One of `development`, `testing`, `staging`, `production`. |
| `MAX_PAYLOAD_SIZE_BYTES` | `1048576` (1 MB) | Positive integer. Enforced on HTTP bodies, `Content-Length`, and chunked streams. |
| `SESSION_TTL_SECONDS` | `3600` | Positive integer idle TTL before `EXPIRED`. |
| `LOG_LEVEL` | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `MAX_AUDIO_BYTES` | `1000000` | Positive integer per audio request. |
| `MAX_CHUNKS_PER_REQUEST` | `500` | Positive integer chunk count cap. |
| `STT_PROVIDER` | `mock` | `mock` or `deepgram` (`deepgram` requires `DEEPGRAM_API_KEY`). |
| `BACKEND_API_KEY` | unset (`dev-local-key` fallback on localhost/mock) | Explicit `X-API-Key` or `Authorization: Bearer <token>` must match if supplied. |
| `STREAM_TIMEOUT_SECONDS` | `30.0` (test override `1`) | Idle timeout before closing live SSE stream. |

---

## 5. Safe Mock-Mode Defaults
- Default startup uses `MOCK_MODE=true` and `STT_PROVIDER=mock`.
- No cloud credentials or host desktop modifications are performed.
- Screen capture remains **disabled by default**.

---

## 6. Application Startup and Shutdown

### Recommended Launcher / Direct Uvicorn
```powershell
cd projects\sde-3-voicebot
python run_mock.py
# Or explicitly:
python -m uvicorn src.app:app --app-dir projects/sde-3-voicebot --host 127.0.0.1 --port 8000
```

### Clean Shutdown
- Interactive terminal: press `Ctrl+C` (`SIGINT`) so FastAPI/Uvicorn gracefully cancels active streams.
- Programmatic subprocesses / scripts: send `SIGTERM` / `terminate()`, then wait with bounded timeout.

---

## 7. Health and Readiness Checks
Both root paths and `/api/v1` prefixed paths are served:

```powershell
curl -s http://127.0.0.1:8000/api/v1/health
curl -s http://127.0.0.1:8000/api/v1/ready
```
- `/api/v1/health`: HTTP `200` (`status: "healthy"`, `service`, `version`, `timestamp`).
- `/api/v1/ready`: HTTP `200` when `session_repository`, `audio_module`, and `transcription_module` checks pass; HTTP `503` if degraded.

---

## 8. Session Lifecycle Behaviour (`src/repositories/session_repository.py`)
Allowed state transitions (`RLock`-synchronized):
- `created -> {active, stopped, failed, expired}`
- `active -> {paused, stopping, stopped, completed, failed, expired}`
- `paused -> {active, stopping, stopped, failed, expired}`
- `stopping -> {stopped, completed, failed}`
- Terminal states: `stopped`, `completed`, `failed`, `expired`

Key endpoints (`/api/v1/sessions`):
- `POST /api/v1/sessions` (supports `Idempotency-Key`)
- `POST /api/v1/sessions/{session_id}/transition`, `/pause`, `/resume`, `/stop` (support `Idempotency-Key`)
- `POST /api/v1/sessions/{session_id}/events` (monotonic `sequence_number`, supports `Idempotency-Key`)
- `GET /api/v1/sessions/{session_id}/events` (`limit`, `offset`, `cursor`)

---

## 9. SSE Streaming and Reconnect Behaviour
Endpoint: `GET /api/v1/sessions/{session_id}/events/stream`
- Supports `Last-Event-ID` header, `last_event_id` query param, or `cursor` query param.
- `subscribe_with_history()` atomically snapshots history after `Last-Event-ID` and registers a bounded `asyncio.Queue(maxsize=1000)` so replay transitions into live streaming without dropping or duplicating events.
- Unknown `Last-Event-ID` values fall back cleanly to session history; terminal states (`session_stopped`, `session_expired`, `session_completed`, `session_failed`) flush and close the stream cleanly, releasing queue listeners in `finally`.

---

## 10. Correlation-ID Usage and Log Inspection
- Incoming `X-Correlation-ID` and `X-Request-ID` headers are echoed in every response and error envelope (`error.correlation_id`, `error.request_id`). Missing headers auto-generate `corr-<hex>` / `req-<hex>`.
- `SensitiveDataFilter` + `RedactingFormatter` (`src/core/logging_config.py`, `src/core/security.py`) redact keys matching `token|secret|password|key|auth|credential|jwt|bearer|private|cookie|audio|transcript|screen`, `Bearer ...`, `sk-...`, `Authorization`, `X-API-Key`, and `data:*;base64,...` across JSON access logs, exceptions, and gateway logs.

---

## 11. Running Focused Tests and Full Suite
From `projects/sde-3-voicebot/`:

```powershell
# Focused Week 4 suites
python -m pytest tests/test_concurrency_week4.py tests/test_malformed_week4.py tests/test_reconnect_week4.py tests/test_log_hygiene_week4.py tests/test_openapi_examples_week4.py -v

# Hardening & comprehensive Week 4 suites
python -m pytest tests/test_week4_hardening.py tests/test_week4_comprehensive_coverage.py -v

# Complete Week 1-4 regression suite
python -m pytest tests -q
```

### Dashboard Live Test Runner (`POST` & `GET /api/run-tests`)
- Both `POST /api/run-tests` and backward-compatible `GET /api/run-tests` execute fixed `python -m pytest tests -q` with sanitized environment, single-flight `_test_runner_lock` (`429` if busy), 120s timeout termination, and localhost/non-production enforcement (`403` otherwise). No arbitrary shell command input is accepted.

---

## 12. Normal Demo Procedure
See `docs/DEMO.md` and run from `projects/sde-3-voicebot/`:
```powershell
python demo/demo_week4_release.py
# Or individual Week 4 happy-path demo:
python demo/demo_normal_scenario.py
```

---

## 13. Failure Demo Procedure
```powershell
python demo/demo_failure_scenario.py
```
Verifies malformed JSON (`400 BAD_REQUEST`), missing fields (`422 VALIDATION_ERROR`), unsupported media type (`415`), illegal transition (`409`), oversized body (`413`), and zero raw secrets in server logs.

---

## 14. Troubleshooting Table

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| Startup fails with `Production credentials missing` | `MOCK_MODE=false` without API keys | Set `MOCK_MODE=true` for local/offline mode or export `BACKEND_API_KEY` / provider key. |
| Startup fails with `Invalid PORT` or `Invalid MAX_PAYLOAD_SIZE_BYTES` | Non-numeric or `<= 0` env var | Fix `.env`/environment value to a valid positive integer (`PORT` in `1..65535`). |
| HTTP `401 UNAUTHORIZED` on localhost | Invalid `X-API-Key` or malformed/non-Bearer `Authorization` header | Omit auth headers in localhost mock mode or pass matching `X-API-Key` / `Authorization: Bearer <key>`. |
| HTTP `415 UNSUPPORTED_MEDIA_TYPE` | `POST`/`PUT`/`PATCH` sent with unsupported `Content-Type` | Send `Content-Type: application/json`. |
| HTTP `413 PAYLOAD_TOO_LARGE` | Request body or chunked stream exceeds `MAX_PAYLOAD_SIZE_BYTES` | Reduce payload size or raise `MAX_PAYLOAD_SIZE_BYTES` for authorized large requests. |
| SSE stream closes without new live events | `STREAM_TIMEOUT_SECONDS` idle expiry or session entered terminal state | Reconnect using the last received `id:` in `Last-Event-ID`. |
| OpenAPI UI returns stale schema | Server started before code edits | Restart `uvicorn` process. |

---

## 15. Known Limitations
- State, approvals, rate limits, and idempotency keys are stored **in memory** (`InMemorySessionRepository`, `InMemoryIdempotencyManager`); state resets on server restart (see `docs/KNOWN_LIMITATIONS.md`).
- Single-process architecture (multiple Uvicorn `--workers` do not share in-memory sessions).
- Live LLM/Deepgram network adapters are not exercised in `MOCK_MODE=true`.

---

## 16. Safe Handling of Credentials and Sensitive Data
- Never commit `.env` files, real API tokens (`sk-...`), raw user audio recordings, screenshots, or unredacted transcripts.
- Verify logs contain `[REDACTED]` instead of raw credentials/payloads whenever adding new routes or gateways (`tests/test_log_hygiene_week4.py`).

