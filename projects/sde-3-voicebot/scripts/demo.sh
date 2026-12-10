#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SERVER_PID=""

cleanup() {
  if [[ -n "${SERVER_PID}" ]] && kill -0 "${SERVER_PID}" 2>/dev/null; then
    kill "${SERVER_PID}" 2>/dev/null || true
    wait "${SERVER_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

PYTHON_BIN="python3"
command -v "${PYTHON_BIN}" >/dev/null 2>&1 || PYTHON_BIN="python"

if [[ -z "${BASE_URL}" ]]; then
  export MOCK_MODE="true"
  export STT_PROVIDER="mock"
  export ENVIRONMENT="development"
  export PYTHONPATH="${PROJECT_DIR}/src:${PROJECT_DIR}"

  PORT="$("${PYTHON_BIN}" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1]); s.close()")"
  BASE_URL="http://127.0.0.1:${PORT}"

  (cd "${PROJECT_DIR}" && "${PYTHON_BIN}" -m uvicorn src.app:app --host 127.0.0.1 --port "${PORT}" >/dev/null 2>&1) &
  SERVER_PID="$!"

  for _ in $(seq 1 60); do
    if curl -fsS "${BASE_URL}/api/v1/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.25
  done
  curl -fsS "${BASE_URL}/api/v1/health" >/dev/null
fi

echo "=== 1. NORMAL SCENARIO ==="
S_JSON="$(curl -fsS -X POST "${BASE_URL}/api/v1/sessions" -H "Content-Type: application/json" -d '{"metadata":{"demo":"sh"}}')"
SID="$(printf '%s' "${S_JSON}" | "${PYTHON_BIN}" -c "import sys,json; print(json.load(sys.stdin)['session_id'])")"
echo "Created session: ${SID}"
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/transition" -H "Content-Type: application/json" -d '{"to_state":"active"}' >/dev/null
E1_JSON="$(curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/events" -H "Content-Type: application/json" -d '{"event_type":"demo_msg","payload":{"n":1}}')"
E1_ID="$(printf '%s' "${E1_JSON}" | "${PYTHON_BIN}" -c "import sys,json; print(json.load(sys.stdin)['event_id'])")"
echo "Recorded event #1: ${E1_ID}"

echo "=== 2. RECONNECT SCENARIO ==="
curl -fsS "${BASE_URL}/api/v1/sessions/${SID}/events/stream?replay_only=true" >/dev/null
echo "Disconnected after last event ID: ${E1_ID}"
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/events" -H "Content-Type: application/json" -d '{"event_type":"demo_msg","payload":{"n":2}}' >/dev/null
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/events" -H "Content-Type: application/json" -d '{"event_type":"demo_msg","payload":{"n":3}}' >/dev/null
REPLAY_OUT="$(curl -fsS -H "Last-Event-ID: ${E1_ID}" "${BASE_URL}/api/v1/sessions/${SID}/events/stream?replay_only=true")"
printf '%s\n' "${REPLAY_OUT}"

curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/pause" -H "Content-Type: application/json" -d '{"reason":"demo_pause"}' >/dev/null
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/resume" -H "Content-Type: application/json" -d '{"reason":"demo_resume"}' >/dev/null
curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${SID}/stop" -H "Content-Type: application/json" -d '{"reason":"demo_stop"}' >/dev/null
echo "Lifecycle transitions completed -> stopped"

echo "=== 3. LIVE PIPELINE SCENARIO ==="
PIPE_SID="sess-demo-pipe-$(date +%s)"
PIPE_OUT="$(curl -fsS -X POST "${BASE_URL}/api/v1/pipeline/process" -H "Content-Type: application/json" \
  -d "{\"session_id\":\"${PIPE_SID}\",\"audio_base64\":\"UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=\",\"user_query\":\"Why did the server fail to bind port 8000?\",\"format\":\"linear16\",\"sample_rate\":16000}")"
printf '%s\n' "${PIPE_OUT}" | grep -q "${PIPE_SID}"

echo "=== 4. CONCURRENT SESSIONS SCENARIO (10 ISOLATED SESSIONS) ==="
CONC_TMP="$(mktemp -d)"
PIDS=()
for idx in $(seq 0 9); do
  (
    cs="$(curl -fsS -X POST "${BASE_URL}/api/v1/sessions" -H "Content-Type: application/json" -d "{\"metadata\":{\"worker\":${idx}}}")"
    csid="$(printf '%s' "${cs}" | "${PYTHON_BIN}" -c "import sys,json; print(json.load(sys.stdin)['session_id'])")"
    curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${csid}/transition" -H "Content-Type: application/json" -d '{"to_state":"active"}' >/dev/null
    curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${csid}/events" -H "Content-Type: application/json" -d "{\"event_type\":\"sentinel\",\"payload\":{\"marker\":\"SENTINEL-${csid}-${idx}\"}}" >/dev/null
    curl -fsS "${BASE_URL}/api/v1/sessions/${csid}/events" | grep -q "SENTINEL-${csid}-${idx}"
    curl -fsS -X POST "${BASE_URL}/api/v1/sessions/${csid}/stop" -H "Content-Type: application/json" -d '{"reason":"concurrent_demo_done"}' >/dev/null
    echo "${csid}" >"${CONC_TMP}/ok_${idx}"
  ) &
  PIDS+=("$!")
done
for pid in "${PIDS[@]}"; do wait "${pid}"; done
echo "Concurrent isolated sessions completed: $(ls "${CONC_TMP}" | wc -l)"
rm -rf "${CONC_TMP}"

echo "=== 5. FAILURE SCENARIO ==="
FAIL_BODY_FILE="$(mktemp)"
FAIL_STATUS="$(curl -sS -o "${FAIL_BODY_FILE}" -w "%{http_code}" -X POST "${BASE_URL}/api/v1/sessions/${SID}/events" \
  -H "Content-Type: application/json" -H "X-Correlation-ID: corr-demo-sh-fail" -d '{malformed-json')"
echo "HTTP Status: ${FAIL_STATUS}"
cat "${FAIL_BODY_FILE}"
echo ""
rm -f "${FAIL_BODY_FILE}"
if [[ "${FAIL_STATUS}" != "400" ]]; then
  echo "ERROR: Expected 400 BAD_REQUEST" >&2
  exit 1
fi
echo "DEMO PASSED"

