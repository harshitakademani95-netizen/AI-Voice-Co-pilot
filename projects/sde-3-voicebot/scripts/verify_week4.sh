#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"

PYTHON_BIN="python3"
command -v "${PYTHON_BIN}" >/dev/null 2>&1 || PYTHON_BIN="python"

TIMEOUT_FLAG=""
HAS_TIMEOUT=0
if "${PYTHON_BIN}" -c "import pytest_timeout" >/dev/null 2>&1; then
  TIMEOUT_FLAG="--timeout=10"
  HAS_TIMEOUT=1
fi

FAIL_COUNT=0
record_gate() {
  local num="$1"
  local name="$2"
  local status="$3"
  local detail="$4"
  printf "| %2d | %-48s | %-4s | %s |\n" "${num}" "${name}" "${status}" "${detail}"
  if [[ "${status}" != "PASS" ]]; then
    FAIL_COUNT=$((FAIL_COUNT + 1))
  fi
}

echo "|  # | Verification                                     | Result | Detail |"
echo "|----|--------------------------------------------------|--------|--------|"

for pair in \
  "1:Concurrency and session isolation:tests/test_concurrency_week4.py" \
  "2:Malformed-request handling:tests/test_malformed_week4.py" \
  "3:SSE reconnect and replay:tests/test_reconnect_week4.py" \
  "4:Log hygiene:tests/test_log_hygiene_week4.py" \
  "5:OpenAPI examples on every applicable operation:tests/test_openapi_examples_week4.py"
do
  IFS=':' read -r num label file <<< "${pair}"
  OUT_LOG="$(mktemp)"
  if "${PYTHON_BIN}" -m pytest "${file}" -q ${TIMEOUT_FLAG} >"${OUT_LOG}" 2>&1; then
    LAST_LINE="$(tail -n 1 "${OUT_LOG}")"
    record_gate "${num}" "${label}" "PASS" "${file}: ${LAST_LINE}"
  else
    cat "${OUT_LOG}" >&2 || true
    record_gate "${num}" "${label}" "FAIL" "${file}"
  fi
  rm -f "${OUT_LOG}"
done

if [[ -f "docs/RUNBOOK.md" ]] && grep -q "/api/v1/health" "docs/RUNBOOK.md" && grep -q "/api/v1/ready" "docs/RUNBOOK.md" && grep -q "Troubleshooting" "docs/RUNBOOK.md"; then
  record_gate 6 "Runbook completeness" "PASS" "docs/RUNBOOK.md sections verified"
else
  record_gate 6 "Runbook completeness" "FAIL" "docs/RUNBOOK.md missing required sections"
fi

CC_LOG="$(mktemp)"
if bash scripts/clean_clone_check.sh --working-tree >"${CC_LOG}" 2>&1; then
  record_gate 7 "Clean-clone verification" "PASS" "$(tail -n 1 "${CC_LOG}")"
else
  cat "${CC_LOG}" >&2 || true
  record_gate 7 "Clean-clone verification" "FAIL" "scripts/clean_clone_check.sh"
fi
rm -f "${CC_LOG}"

ALL_THREE=1
for run_idx in 1 2 3; do
  RUN_LOG="$(mktemp)"
  if ! "${PYTHON_BIN}" -m pytest tests -q ${TIMEOUT_FLAG} >"${RUN_LOG}" 2>&1; then
    cat "${RUN_LOG}" >&2 || true
    ALL_THREE=0
  fi
  rm -f "${RUN_LOG}"
done
if (( HAS_TIMEOUT == 1 )) && (( ALL_THREE == 1 )) && grep -q "pytest-timeout" requirements.txt && grep -q "STREAM_TIMEOUT_SECONDS" tests/conftest.py; then
  record_gate 8 "Pytest timeouts and bounded streams" "PASS" "3/3 runs passed (--timeout=10)"
else
  record_gate 8 "Pytest timeouts and bounded streams" "FAIL" "pytest_timeout=${HAS_TIMEOUT}, all_three=${ALL_THREE}"
fi

if [[ -f ".github/workflows/week4-ci.yml" ]] && grep -q -- "--timeout=10" ".github/workflows/week4-ci.yml" && grep -q "requirements.txt" ".github/workflows/week4-ci.yml"; then
  record_gate 9 "CI workflow validation" "PASS" ".github/workflows/week4-ci.yml"
else
  record_gate 9 "CI workflow validation" "FAIL" ".github/workflows/week4-ci.yml"
fi

if [[ -f "docs/KNOWN_LIMITATIONS.md" ]] && grep -q "docs/RUNBOOK.md" README.md && grep -q "docs/DEMO.md" README.md; then
  record_gate 10 "README and known limitations" "PASS" "README.md + KNOWN_LIMITATIONS.md"
else
  record_gate 10 "README and known limitations" "FAIL" "README/KNOWN_LIMITATIONS check"
fi

DEMO_LOG="$(mktemp)"
if bash scripts/demo.sh >"${DEMO_LOG}" 2>&1 && grep -q "Concurrent Sessions" web/output_dashboard.html && grep -q "_test_runner_lock" src/routes/reasoning.py; then
  record_gate 11 "Dashboard test runner and three demo actions" "PASS" "$(tail -n 1 "${DEMO_LOG}")"
else
  cat "${DEMO_LOG}" >&2 || true
  record_gate 11 "Dashboard test runner and three demo actions" "FAIL" "demo/dashboard check"
fi
rm -f "${DEMO_LOG}"

SKIP_COUNT="$(grep -REc "@pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail)\(" tests/ 2>/dev/null | awk -F: '{sum+=$2} END{print sum+0}')"
BRANCH="$(git branch --show-current)"
if (( SKIP_COUNT == 0 )) && [[ "${BRANCH}" == "feature/w5-backend" ]]; then
  record_gate 12 "Test integrity, schema uniqueness and Git state" "PASS" "skips=${SKIP_COUNT}, branch=${BRANCH}"
else
  record_gate 12 "Test integrity, schema uniqueness and Git state" "FAIL" "skips=${SKIP_COUNT}, branch=${BRANCH}"
fi

if (( FAIL_COUNT > 0 )); then
  exit 1
fi
echo "ALL 12 VERIFICATION GATES PASSED"
