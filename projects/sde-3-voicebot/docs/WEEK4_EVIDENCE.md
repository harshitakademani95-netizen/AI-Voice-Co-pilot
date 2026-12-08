# AI Voice Co-Pilot — Week 4 Release Verification Evidence (`docs/WEEK4_EVIDENCE.md`)

**Project:** `projects/sde-3-voicebot/`  
**Feature Branch:** `feature/w5-backend`  
**Target Branch:** `team/sde-3-voicebot`

---

## 1. Pre-Edit Baseline & Observed Runs

### Historical Pre-Hardening Baseline (Prior Session)
- Command: `python -m pytest projects/sde-3-voicebot/tests -q`
- Result: `636 passed, 0 failed, 0 skipped, 1 warning` (`StarletteDeprecationWarning`)

### Targeted Pre-Fix Run (`task-1520`)
- Command: `python -m pytest projects/sde-3-voicebot/tests/test_sessions_week2.py projects/sde-3-voicebot/tests/test_week4_hardening.py projects/sde-3-voicebot/tests/test_week4_comprehensive_coverage.py -v`
- Result: `104 collected, 101 passed, 3 failed, 0 skipped, 1 warning in 24.19s`

### Live UI Automated Runner Observation (User Screenshot `127.0.0.1:8000/ui/`)
- Result: `655 total tests, 654 passed, 1 failure in 30.636s`
- **655 vs 654 Discrepancy Reconciliation:** `636` pre-Week4-final baseline + `6` tests appended to `test_week4_comprehensive_coverage.py` + `4` (`test_concurrency_week4.py`) + `5` (`test_malformed_week4.py`) + `2` (`test_reconnect_week4.py`) + `1` (`test_log_hygiene_week4.py`) + `1` (`test_openapi_examples_week4.py`) = **655** collected (`654` passed, `1` failed).
- **Root Cause & Fix:** `_extract_examples_from_media()` in `tests/test_openapi_examples_week4.py` resolved top-level `$ref` only and missed `anyOf: [{"$ref": ...}, {"type": "null"}]` emitted by FastAPI/Pydantic v2 for `Optional[...]` request bodies (`POST /sessions`, `/pause`, `/resume`, `/stop`, `/approvals/{id}/approve`, `/reject`). Added recursive `_collect_schema_examples()` traversing `$ref`, `anyOf`, `oneOf`, and `allOf`.
- **Priority 7 & Schema Policy Additions:** Added `test_validation_errors_preserve_circuit_breaker_and_health_checks_isolated` and `test_expired_session_rejects_pipeline_with_409_while_fresh_session_succeeds` in `tests/test_week4_comprehensive_coverage.py`, `test_extra_fields_policy_and_unknown_routes` in `tests/test_malformed_week4.py`, and `test_root_uvicorn_filters_and_trace_id_sanitization_and_payload_bytes` in `tests/test_log_hygiene_week4.py` -> total `def test_*` functions across `tests/*.py` is now **659** (`Skip/xfail count: 0`) pending re-run.
- **Root-Cause Warning & Dashboard Expiration Fixes:** Removed unknown static `timeout`/`timeout_method` INI options from `pyproject.toml` (replaced with `--timeout=10` when `pytest-timeout` is installed + `bounded_test_watchdog` fallback in `tests/conftest.py`, eliminating the 2 `PytestConfigWarning` warnings reported in the 3-warning run); fixed hardcoded dashboard pipeline session IDs (`sess-dashboard-demo`, `session-voice-user`, `session-e2e-pipeline`) in `web/output_dashboard.html`, root `output_dashboard.html`, and `web/app.js` to use unique `Date.now()` IDs while preserving `409 INVALID_STATE_TRANSITION` rejection on genuinely expired sessions.
- **Clean-Clone Script Upgrade:** Updated `scripts/clean_clone_check.ps1` and `scripts/clean_clone_check.sh` to extract committed `HEAD` via `git archive` by default (with `-IncludeWorkingTree` / `--working-tree` optional flag).
- Failures observed and fixed in `tests/test_week4_comprehensive_coverage.py`:
  1. `test_concurrent_pause_resume_stop_race_and_failure_cleanup` (`TypeError`: `cleanup_terminal_sessions` returns `List[str]`, fixed to `len(removed) >= 2`).
  2. `test_payload_limit_exact_boundary_and_invalid_content_length` (`KeyError: 'details'`, fixed to `details_redacted`).
  3. `test_gateway_failure_and_nested_validation_errors_redact_logs_with_correlation_id` (`TypeError`: `configure_logging()` takes `level`, routes to `DynamicStdoutHandler`, fixed with `capsys`).
- Warning root cause: `tests/conftest.py:14: StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.` (`requirements.txt` declares `httpx>=0.27.0`).

---

## 2. Sandbox-Verified Static & Syntax Evidence

1. **PowerShell AST Syntax Parse (`clean_clone_check.ps1`, `demo.ps1`, `verify_week4.ps1`):** Verified via `[System.Management.Automation.Language.Parser]::ParseFile(...)` (pending final 3-file combined check in Step 5).
2. **Test Skip / Xfail Audit:** `Select-String -Path tests\*.py -Pattern "@pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail)\("` -> `0` skipped or xfailed tests.
3. **Duplicate Schema Audit:** Inspected all `class .*(BaseModel):` definitions across `src/models/*.py`, `src/gateways/schemas.py`, and `src/routes/*.py` -> `0` duplicate models.
4. **Dashboard Cleanup Audit:** `Select-String` across `web/index.html`, `web/output_dashboard.html`, and root `output_dashboard.html` -> `0` occurrences of `578`, `Week 3`, or `100% VERIFIED`.
5. **Runbook Completeness:** `docs/RUNBOOK.md` and `docs/OPERATIONAL_RUNBOOK.md` cover prerequisites, venv/dependencies, env config, mock defaults, startup/shutdown, `/api/v1/health` & `/api/v1/ready`, lifecycle/SSE reconnect, correlation logs, tests, demos, troubleshooting, known limitations, and credential safety.

---

## 3. Final Post-Edit Runtime Verification Evidence (Observed Outputs)

### A. Python Interpreter & Dependency State
- Interpreter: `C:\Users\vaish\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\python.exe` (`Python 3.13.14`)
- Installed test tooling: `pytest 8.4.2`, `pytest-timeout 2.4.0`

### B. Full Pytest & Focused Week 4 Suite Runs
1. **Final Focused Week 4 Suites (`task-2180`, 7 files with `--timeout=10 --timeout-method=thread`):**
   - Command: `python -m pytest tests/test_concurrency_week4.py tests/test_malformed_week4.py tests/test_reconnect_week4.py tests/test_log_hygiene_week4.py tests/test_openapi_examples_week4.py tests/test_week4_hardening.py tests/test_week4_comprehensive_coverage.py -q --timeout=10 --timeout-method=thread`
   - Result: `82 passed, 1 warning in 13.24s` (`timeout: 10.0s`, `timeout method: thread`)
2. **Standalone Complete Pytest Suite (`task-2228`, current 660-test code):**
   - Command: `python -m pytest tests -q --timeout=10 --timeout-method=thread`
   - Result: `660 passed, 1 warning in 26.90s` (`collected 660 items`, `0` failed, `0` skipped, only `StarletteDeprecationWarning` from `starlette.testclient`)

### C. Release Verification Suite (`scripts/verify_week4.ps1`, `task-2236`, Duration `2m48s`, exit code `0`)
All **12 Verification Gates** printed `PASS`:
1. `Concurrency and session isolation` -> `PASS` (`5 passed, 1 warning in 3.75s`)
2. `Malformed-request handling` -> `PASS` (`6 passed, 1 warning in 0.82s`)
3. `SSE reconnect and replay` -> `PASS` (`2 passed, 1 warning in 0.42s`)
4. `Log hygiene` -> `PASS` (`2 passed, 1 warning in 0.30s`)
5. `OpenAPI examples on every applicable operation` -> `PASS` (`1 passed, 1 warning in 0.42s`)
6. `Runbook completeness` -> `PASS` (`All 15 sections verified`)
7. `Clean-clone verification` (`scripts/clean_clone_check.ps1 -IncludeWorkingTree`) -> `PASS` (`[6/6] Live smoke workflow passed (session_id=session-b02063e1) | CLEAN CLONE CHECK PASSED`)
8. `Pytest timeouts and bounded streams` (3 consecutive full `pytest` runs with `--timeout=10 --timeout-method=thread`) -> `PASS` (`pytest_timeout=True`):
   - `Run#1(rc=0, 14.3s)`: `660 passed, 1 warning in 12.86s`
   - `Run#2(rc=0, 14.3s)`: `660 passed, 1 warning in 12.83s`
   - `Run#3(rc=0, 14.2s)`: `660 passed, 1 warning in 12.74s`
9. `CI workflow validation` -> `PASS` (`.github/workflows/week4-ci.yml`)
10. `README and known limitations` -> `PASS` (`README.md + KNOWN_LIMITATIONS.md`)
11. `Dashboard test runner and three demo actions` -> `PASS` (`ui=True, demo=True [10 concurrent sessions], dashboardTest=True`)
12. `Test integrity, schema uniqueness and Git state` -> `PASS` (`skips=0, dupSchemas=0, branch=feature/w5-backend, scripts=True`)
- **Python Unified Release Demo (`python demo/demo_week4_release.py`):** Exited `0` (`[PASS] Normal, Reconnect, and Failure demo scenarios verified end-to-end.`).

### D. Final Live Backend & Dashboard HTTP Verification (`http://127.0.0.1:8000`, `task-2189` & live probe)
Verified against freshly restarted Uvicorn daemon (`task-2187`, `PID 14188`) serving the latest code:
- `GET /api/v1/health` -> `200`; `GET /api/v1/ready` -> `200`
- `GET /ui/output_dashboard.html` -> `200` (`runNormalLifecycle`, `actionInFlight`, `fetchWithTimeout`, `length: 10`, `Failure Scenario`, `Reconnect / Replay`, `Concurrent Sessions` all present); JS validated via `node --check` (`JS_CHECK_OK`)
- **Normal Lifecycle (`POST /sessions` -> `transition(active)` -> `events` -> `pause` -> `resume` -> `stop`):** `201 -> active -> 201 -> paused -> active -> stopped`
- **Live Pipeline (`POST /api/v1/pipeline/process`, `prompt_version: "v1.0.0"`):** `200 completed` (`events: 10`); invalid `prompt_version: "v1"` -> `422 VALIDATION_ERROR`
- **Failure Scenario (`POST /api/v1/sessions` malformed `{malformed-json`):** `400 BAD_REQUEST` (`corr-live-fail`)
- **Reconnect / Replay (`GET /api/v1/sessions/{sid}/events/stream?replay_only=true` with `Last-Event-ID`):** `200` (`has_turn2: True, no_turn1: True`)
- **Concurrent Sessions (10 parallel threads `SENTINEL-<sid>-0`..`9`):** `10` sessions created, `10` unique IDs, all `201/201`, all isolated
- **Live Test Runner (`POST /api/run-tests`):** `200` (`passed: 660, total: 660, failed: 0, skipped: 0, warnings: 1, exit_code: 0, duration: 27.838s`)

### E. Remaining Environment Boundaries (`NOT VERIFIED`)
1. **Browser DevTools Live UI Click Automation (`NOT VERIFIED`):** `chrome_devtools` MCP failed with `ENOENT` at `C:\Users\vaish\AppData\Local\Google\Chrome\User Data\DevToolsActivePort` (browser remote debugging inactive; backend API calls invoked by all 6 dashboard buttons were verified directly via HTTP in section D).
2. **POSIX Bash / WSL Execution (`NOT VERIFIED`):** Confirmed `wsl --list --quiet` reports WSL is not installed and no Git Bash binary exists on this Windows host; `.sh` scripts (`scripts/demo.sh`, `scripts/clean_clone_check.sh`, `scripts/verify_week4.sh`) remain target-checked in Linux CI (`week4-ci.yml`).
3. **Remote GitHub Actions CI & Git Commits (`NOT VERIFIED`):** Remote CI requires pushing; changes remain in the working tree on `feature/w5-backend` (`main` untouched) pending user authorization.
4. **Submission Packaging:** Clean instructor submission ZIP generated at `week4_FINAL_SUBMISSION.zip` (repo root) excluding `.git`, virtual environments, `__pycache__`, `.pytest_cache`, `node_modules`, and `.env`/secret files.

