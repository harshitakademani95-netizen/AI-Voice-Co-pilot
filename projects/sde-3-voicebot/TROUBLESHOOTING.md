# Troubleshooting Guide — AI Voice Co-Pilot (W6 Frontend & UX)

This beginner-friendly guide walks you through starting **AI Voice Co-Pilot**, running offline **Demo Mode**, fixing common microphone/backend/connection issues, and verifying the application before live demonstrations.

---

## 1. Project Setup Requirements & Clean-Clone Commands

### Prerequisites
- **Python:** 3.10+ (verified with Python 3.14.0 inside `.venv`)
- **Node.js:** 18+ and `npm`
- **Modern Browser:** Google Chrome, Microsoft Edge, or Firefox (with Web Audio / `MediaDevices` support for live mic and screen sharing tests)

### Clean-Clone Setup Commands
```powershell
# 1. Clone and enter the SDE-3 Voice Bot project directory
git clone https://github.com/harshitakademani95-netizen/AI-Voice-Co-pilot.git
cd AI-Voice-Co-pilot
git checkout feature/w6-frontend-4
cd projects/sde-3-voicebot

# 2. Set up Python virtual environment & backend packages
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Install frontend dependencies
npm install
```

*(macOS/Linux users replace `.\.venv\Scripts\python.exe` with `./.venv/bin/python`.)*

---

## 2. How to Start the Frontend and Backend

Open **two terminal windows** in the project root folder:

### Terminal 1 — FastAPI Backend (`http://127.0.0.1:8000`)
```powershell
.\.venv\Scripts\python.exe -m uvicorn src.app:app --host 127.0.0.1 --port 8000
```
Check that it is healthy by opening: http://127.0.0.1:8000/health or Swagger UI at http://127.0.0.1:8000/docs.

### Terminal 2 — React / Vite Frontend (`http://127.0.0.1:5173`)
```powershell
npm run dev -- --host 127.0.0.1 --port 5173
```
Open the dashboard at: http://localhost:5173.

---

## 3. Microphone Permission Denied — How to Enable Permission

**Symptoms:**
- Microphone panel shows `Microphone Access Blocked` and a red `denied` badge.
- Clicking Voice Input shows `Microphone unavailable.` and marks Stage 1 (`Audio`) as `Failed`.

**How to fix:**
1. **In Browser Settings:** Click the padlock/site-settings icon next to `localhost:5173` in your address bar → change **Microphone** from **Block** to **Allow** → reload the page.
2. **In App UI:** Click **Grant Microphone Permission** in the denied banner, or select `granted` in the **Demo: set microphone permission** dropdown.
3. Verify the Windows/macOS Privacy Settings allow your browser to access the microphone.

---

## 4. Microphone Not Detected — Common Checks

**Symptoms:** Clicking the mic button shows an error or no live waveform appears.

**Checklist:**
- Confirm a microphone is plugged in and selected as your OS default recording device.
- Close other conferencing apps (Zoom, Teams, Discord) that lock exclusive mic access.
- If testing on a headless device without a physical microphone, use **Simulate Voice Query**, **Run Full Session Pipeline (E2E)**, or **Day 7 / Week 4 Demo Mode**, which cleanly fall back to deterministic PCM frames (`16kHz`) without crashing.

---

## 5. Backend Offline — How to Identify and Resolve It

**Symptoms:**
- Top banner remains amber **Mock Mode** (`Mock Workspace`).
- Clicking **Connect Live Backend** displays an alert: `Live backend at http://localhost:8000 is unreachable...`
- Badge shows `Live Backend: disconnected (offline)` (the app **never** shows `Live Backend: connected` when FastAPI is offline).

**How to resolve:**
1. Confirm Terminal 1 is running Uvicorn on port `8000` using `.venv\Scripts\python.exe` (global `python` on Windows may point to a Microsoft Store alias without FastAPI installed).
2. Test `http://127.0.0.1:8000/health` in your browser. It should return `{"status":"healthy"}`.
3. Once FastAPI is running, click **Retry Live** or **Connect Live Backend** in **Session Controls**.

---

## 6. Connection Lost — Reconnecting and Recovering a Session

**Symptoms:** SSE stream disconnects mid-session (`Live Backend: reconnecting...`), or a transient backend timeout appears.

**How it recovers automatically & what to do:**
1. The client's `subscribeSessionEvents` tracks `last_event_id` and automatically retries with backoff while preventing duplicate `EventSource` connections.
2. Upon reconnect, missed events are replayed from `/api/v1/sessions/{id}/events/stream?last_event_id=...` with client & backend deduplication so no duplicate entries appear and session state (`active` / `rejected` approvals / Screen Context OFF) stays intact.
3. If max retries are exceeded after a prolonged outage, click **Retry Live** in **Session Controls** once the backend returns.

---

## 7. Transcription Not Appearing — Troubleshooting Steps

1. Confirm your session status in **Session Controls** is **`active`** (not `paused` or `ended`). Audio capture is intentionally blocked when paused or ended.
2. Check **Microphone & Voice Input** is `granted` and **not muted**.
3. Verify `POST /api/v1/voice/transcribe` returns `200 OK` on FastAPI (`mock_mode=true` uses `DeterministicFakeTranscriber` offline).
4. In **Transcript & Execution Timeline**, ensure the category filter dropdown is set to **`All Events`** (not filtered to a different category).

---

## 8. Demo Mode — How to Run Without Backend API Keys

Demo Mode is completely standalone and requires **zero external paid API keys** and **no running backend**:
1. Ensure top banner displays **Mock Mode** (or click **Use Mock Mode** in Session Controls if currently connected to Live Backend).
2. In the **Day 7 Interactive Demo** card (labeled **Simulated Data (No Backend Keys Required)**):
   - Click **Autoplay Demo** or **Next Step** to run Stages 1 → 6 step-by-step to **`6 of 6 stages completed (100%)`**.
   - Click **Demo: Approval Path** to see interim → final transcript → reasoning → **Approval Dialog** (test clicking **Authorize & Execute** to run safely, OR **Reject Action** to verify execution is strictly blocked).
   - Click **Demo: Timeout & Recovery** to see a simulated `504` timeout (`Failed` stage + `reconnecting` state) automatically recover cleanly without duplicates or lost session state.
   - Click **Reset** at any time to clear all timeline events, errors, and workflow stages back to `0 of 6 (0%)`.

---

## 9. Common Errors & Solutions

| Error Message | Cause | Fix |
|---|---|---|
| `ModuleNotFoundError: No module named 'fastapi'` | Ran global `python` instead of `.venv` | Use `.\.venv\Scripts\python.exe -m uvicorn ...` |
| `Session is currently paused / has ended` | Tried capturing audio while paused/ended | Click **Resume** or **Start Session** |
| `Cannot execute action: rejected by user` (`403`) | Safety gate enforcing permanent rejection | Expected safety behavior; create a new request if intentional |
| `Duplicate execution prevented` (`409`) | Same `approval_id` executed twice | Expected idempotency guard; trigger a fresh workflow turn |
| `Screen capture permission was denied or cancelled` | Dismissed browser `getDisplayMedia` prompt | Keep OFF (protected) or click the switch again and allow sharing |

---

## 10. Known Limitations

1. **Offline Deterministic STT & Reasoning:** Unless external speech/LLM keys are added to backend config, FastAPI runs in `MOCK_MODE=true` using `DeterministicFakeTranscriber` and `MockReasoningEngine`.
2. **Ephemeral In-Memory Storage:** Backend sessions, SSE event logs, and approval audit records are stored in memory per server process (`MOCK_MODE`); restarting Uvicorn clears prior session IDs cleanly.
3. **Host Browser Hardware Permissions:** Physical microphone audio recording (`MediaRecorder`) and screen sharing (`getDisplayMedia`) depend on host browser security context (`localhost` / `https`) and user permission approval.
