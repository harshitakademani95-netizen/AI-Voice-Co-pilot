# Deterministic Workflow Replay Fixtures (Week 4 – Day 25)

## Purpose
These versioned JSON fixtures allow previously recorded workflow scenarios to be reproduced deterministically using the canonical `WorkflowExecutor`, `WorkflowPlan`, `CheckpointStore`, `IdempotencyStore`, and `ProgressEmitter` without external services or random/uncontrolled side effects.

## Fixture Schema (`schema_version: "1.0"`)
Each `.json` fixture must include:
- `schema_version`: `"1.0"`
- `fixture_id`: Unique fixture identifier
- `scenario`: One of:
  - `approve_and_execute`
  - `execute_with_failure`
  - `execute_pending_approval`
  - `reject_and_execute`
  - `timeout_then_resume`
  - `duplicate_submission`
- `granted_scopes`: List of permission scopes (e.g. `["task:read", "report:write"]`)
- `workflow_id` & `run_id`: Deterministic workflow/run identifiers
- `steps`: Ordered list of `WorkflowStep` dictionaries
- `deterministic_responses`: Map of `step_id -> output` returned by mock handlers during replay
- `expected`: Expected `final_state`, `step_statuses`, and `approval_status`

## Adding a New Fixture
1. Create a new `<NN>_<name>.json` file in `tests/fixtures/replay/` following `schema_version: "1.0"`.
2. Use only allow-listed mock tools (`mock_task_checker`, `mock_report_generator`).
3. Run the replay test suite:
   ```powershell
   python -m pytest tests/test_week4_replay.py -v
   ```
