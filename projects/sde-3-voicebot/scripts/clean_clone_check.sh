#!/usr/bin/env bash
set -euo pipefail

INCLUDE_WORKING_TREE="${1:-}"
STARTUP_TIMEOUT_SECONDS="${STARTUP_TIMEOUT_SECONDS:-15}"
TEST_TIMEOUT_SECONDS="${TEST_TIMEOUT_SECONDS:-10}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${PROJECT_DIR}/../.." && pwd)"

TEMP_ROOT="$(mktemp -d)"
SERVER_PID=""

cleanup() {
  if [[ -n "${SERVER_PID}" ]] && kill -0 "${SERVER_PID}" 2>/dev/null; then
    kill "${SERVER_PID}" 2>/dev/null || true
    wait "${SERVER_PID}" 2>/dev/null || true
  fi
  rm -rf "${TEMP_ROOT}"
}
trap cleanup EXIT

echo "=== AI Voice Co-Pilot Clean-Environment Check (Bash) ==="

cd "${REPO_ROOT}"
if [[ "${INCLUDE_WORKING_TREE}" == "--working-tree" ]]; then
  FILE_LIST="$(git ls-files --cached --others --exclude-standard projects/sde-3-voicebot)"
  while IFS= read -r rel; do
    case "${rel}" in
      *.venv*|*__pycache__*|*.pytest_cache*|*node_modules*) continue ;;
    esac
    if [[ -f "${REPO_ROOT}/${rel}" ]]; then
      mkdir -p "${TEMP_ROOT}/$(dirname "${rel}")"
      cp "${REPO_ROOT}/${rel}" "${TEMP_ROOT}/${rel}"
    fi
  done <<< "${FILE_LIST}"
else
  git archive HEAD projects/sde-3-voicebot | tar -x -C "${TEMP_ROOT}"
fi

CLEAN_PROJECT_DIR="${TEMP_ROOT}/projects/sde-3-voicebot"
echo "[1/6] Staged clean project tree at: ${CLEAN_PROJECT_DIR}"

PYTHON_BIN="python3"
command -v "${PYTHON_BIN}" >/dev/null 2>&1 || PYTHON_BIN="python"

"${PYTHON_BIN}" -m venv "${TEMP_ROOT}/.venv"
if [[ -x "${TEMP_ROOT}/.venv/bin/python" ]]; then
  VENV_PY="${TEMP_ROOT}/.venv/bin/python"
else
  VENV_PY="${TEMP_ROOT}/.venv/Scripts/python.exe"
fi

"${VENV_PY}" -m pip install --upgrade pip
"${VENV_PY}" -m pip install -r "${CLEAN_PROJECT_DIR}/requirements.txt"
echo "[2/6] Installed requirements.txt inside fresh .venv"

export MOCK_MODE="true"
export STT_PROVIDER="mock"
export ENVIRONMENT="development"
export PYTHONPATH="${CLEAN_PROJECT_DIR}/src:${CLEAN_PROJECT_DIR}"

cd "${CLEAN_PROJECT_DIR}"
"${VENV_PY}" -m pytest tests -q --timeout="${TEST_TIMEOUT_SECONDS}"
echo "[3/6] Full pytest regression suite passed"

PORT="$("${VENV_PY}" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1]); s.close()")"
"${VENV_PY}" -m uvicorn src.app:app --host 127.0.0.1 --port "${PORT}" >"${TEMP_ROOT}/uvicorn.log" 2>&1 &
SERVER_PID="$!"

BASE_URL="http://127.0.0.1:${PORT}"
ELAPSED=0
HEALTHY=0
while (( ELAPSED < STARTUP_TIMEOUT_SECONDS * 4 )); do
  if ! kill -0 "${SERVER_PID}" 2>/dev/null; then
    cat "${TEMP_ROOT}/uvicorn.log" >&2 || true
    echo "ERROR: Uvicorn exited prematurely." >&2
    exit 1
  fi
  if curl -fsS "${BASE_URL}/api/v1/health" >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  sleep 0.25
  ELAPSED=$((ELAPSED + 1))
done

if (( HEALTHY != 1 )); then
  echo "ERROR: Health check timed out after ${STARTUP_TIMEOUT_SECONDS}s." >&2
  exit 1
fi
echo "[4/6] Server healthy at ${BASE_URL}/api/v1/health"

curl -fsS "${BASE_URL}/api/v1/ready" | grep -q '"ready"'
echo "[5/6] Readiness check passed"

SESSION_JSON="$(curl -fsS -X POST "${BASE_URL}/api/v1/sessions" -H "Content-Type: application/json" -d '{"metadata":{"smoke":"sh"}}')"
SID="$(printf '%s' "${SESSION_JSON}" | "${VENV_PY}" -c "import sys,json; print(json.load(sys.stdin)['session_id'])")"
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/transition" -H "Content-Type: application/json" -d '{"to_state":"active"}' >/dev/null
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/events" -H "Content-Type: application/json" -d '{"event_type":"smoke_event","payload":{"ok":true}}' >/dev/null
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/stop" -H "Content-Type: application/json" -d '{"reason":"smoke_done"}' | grep -q '"stopped"'
echo "[6/6] Live smoke workflow passed (session_id=${SID})"
echo "CLEAN CLONE CHECK PASSED"
