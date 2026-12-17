# Week 4 Formal Test Evidence

**Branch:** `feature/w4-agentic-workflow-2`
**Base HEAD:** `e415809 Agentic Workflow-Suhani A-Week 3`

## 1. Local Test & Demo Execution Results

| Check | Command | Result | Details |
|---|---|---|---|
| **Complete Test Suite** | `python -m pytest -q` | **PASS** | **445 passed, 0 failed, 0 skipped**, 3 warnings (`27.50s`, local execution) |
| **Week 4 Focused Suite** | `python -m pytest tests/test_week4_failure_injection.py tests/test_week4_replay.py tests/test_week4_policy_matrix.py -v` | **PASS** | **30 passed, 0 failed**, 2 warnings (`1.18s`, local execution) — Failure Injection (15), Replay & Redaction (9), Policy Matrix & Credential/Exception Hardening (6) |
| **Week 4 Final Demo** | `python demo_week4.py` | **PASS** | Exit code `0` (local execution) — Scenarios A, B, C, D passed; `0` prohibited tool calls |
| **Diff Hygiene** | `git diff --check` | **PASS** | Exit code `0` |

## 2. Clean-Environment Verification
- Earlier clean-clone verification (`%TEMP%\w4_clean_clone_verify`) verified `demo_week3.py`, `demo_week4.py`, and the Week 4 test suite (`26 passed` at that stage) without local `data/` or `.pytest_cache/`.
- Repeating a fresh-venv `pip install -r requirements.txt` was **not** performed in this final pass because `C:` currently has only `~128 MB` free disk space; `python -m pytest -q` (`445 passed`) and `python demo_week4.py` (`exit 0`) were verified locally in the existing Python 3.14.7 environment with `W4_*` auth env vars unset.

## 3. GitHub Actions CI Workflow Status
- **Workflow file:** `.github/workflows/tests.yml` (triggers on `push` and `pull_request`, Python `3.12`, `pip install -r requirements.txt`, `python -m pytest -q`, `python demo_week4.py`).
- **Execution status:** **Pending remote execution** — exact commands were verified locally, but GitHub Actions has not yet run remotely because changes are not yet committed or pushed.
