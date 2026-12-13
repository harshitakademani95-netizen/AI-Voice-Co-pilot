# AI Voice Co-Pilot (Context-Aware Multimodal Desktop Companion)

> **Workstream W6 — Frontend & UX (Weeks 1–4 Complete)**  
> Branch: `feature/w6-frontend` | Built with FastAPI + React / TypeScript / Vite

---

## 1. Project Overview

**AI Voice Co-Pilot** is an accessible, human-in-the-loop desktop voice assistant dashboard uniting a **FastAPI** backend (`http://127.0.0.1:8000`) with a **React + TypeScript + Vite** frontend (`http://localhost:5173`). Users capture spoken queries, view live interim-to-final speech transcripts, track six orchestrated workflow stages in real time over Server-Sent Events (SSE), inspect workspace/source context with strict privacy defaults, and approve or reject sensitive tool executions before any backend side effect runs.

### Implemented Milestones
- **Week 1 (Days 1–7):** Accessible `AppShell` (skip link & landmarks), `MockModeBanner`, session lifecycle controls, microphone permissions/mute/interrupt, chronological `TranscriptTimeline`, strict TypeScript `MockApiClient` (zero `any` types), and Day 7 Interactive Demo runner.
- **Week 2 (Days 8–14):** Functional Pause/Resume audio gating, capture & offline/loading/error status indicators, interim-to-final replacement, revision history with confidence meters, privacy-first `ContextPanel` (`Screen Context` OFF by default), keyboard navigation, `:focus-visible`, and `aria-live` announcements.
- **Week 3 (Days 15–21):** Live FastAPI integration, real base64 WAV/PCM upload (`POST /api/v1/voice/transcribe`) and `MediaRecorder`/`SpeechRecognition` capture, SSE subscription (`/api/v1/sessions/{id}/events/stream`) with `Last-Event-ID`/`cursor` replay, single-connection deduplication, 6-stage dynamic workflow progress (`Pending`, `In Progress`, `Completed`, `Failed`), safety-enforced `ApprovalDialog` (`403` rejection block, `409` duplicate execution block, `/audit` logging), and 1-click E2E execution to **6 of 6 (100%)**.
- **Week 4 (Days 22–30):** Automated E2E user journey tests (Normal Flow, Rejected Approval, Timeout Recovery), automated `axe-core` accessibility verification, modal focus restoration back to triggering control, responsive mobile/tablet/desktop CSS hardening, standalone Demo Mode with failure/recovery scenario, `TROUBLESHOOTING.md`, and clean-checkout release validation.

---

## 2. Technologies Used

- **Frontend:** React 18, TypeScript 5.6, Vite 5.4, Lucide Icons, custom responsive CSS
- **Backend:** Python 3.10+ (verified 3.14), FastAPI, Uvicorn, Pydantic v2, Starlette SSE, `httpx`
- **Testing & Accessibility:** Vitest 2.1, React Testing Library, `user-event`, `jsdom`, `axe-core`, `pytest`, `pytest-asyncio`

---

## 3. Prerequisites

- **Python:** 3.10 or higher
- **Node.js:** 18+ and `npm`
- **Git:** 2.x+

---

## 4. Clean-Clone Installation Steps

```powershell
# 1. Clone the repository and enter the SDE-3 Voice Bot project directory
git clone https://github.com/harshitakademani95-netizen/AI-Voice-Co-pilot.git
cd AI-Voice-Co-pilot
git checkout feature/w6-frontend-4
cd projects/sde-3-voicebot

# 2. Create & populate the Python virtual environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Install frontend dependencies
npm install
```

*(On macOS/Linux, use `./.venv/bin/python` instead of `.\.venv\Scripts\python.exe`.)*

---

## 5. Starting Backend & Frontend

Open **two terminals** at the repository root:

```powershell
# Terminal 1 — FastAPI Backend (:8000)
.\.venv\Scripts\python.exe -m uvicorn src.app:app --host 127.0.0.1 --port 8000

# Terminal 2 — React / Vite Frontend (:5173)
npm run dev -- --host 127.0.0.1 --port 5173
```

- **Frontend Dashboard:** http://localhost:5173
- **Swagger API Docs:** http://127.0.0.1:8000/docs
- **Health Endpoint:** http://127.0.0.1:8000/health

---

## 6. Demo Mode Instructions (No API Keys / No Live Backend Required)

The dashboard works completely standalone in **Mock / Demo Mode**:
1. Confirm **Mock Mode** is displayed in the top banner (or click **Use Mock Mode** in **Session Controls**).
2. In **Day 7 Interactive Demo** (`Simulated Data (No Backend Keys Required)`):
   - **Autoplay Demo** / **Next Step**: Walks through all 6 workflow stages cleanly to **`6 of 6 stages completed (100%)`**.
   - **Demo: Approval Path**: Simulates interim -> final transcript, AI reasoning, and opens the **Approval Dialog** (`Authorize & Execute` or `Reject Action`).
   - **Demo: Timeout & Recovery**: Simulates a backend timeout failure (`Failed` + `reconnecting`), then automatically recovers to completion without duplicate events or lost session state.
   - **Reset**: Clears timeline events, errors, modal state, and resets stages to `0 of 6 (0%)`.

---

## 7. Automated Test & Build Commands

```powershell
# Backend test suite (370 tests from projects/sde-3-voicebot)
python -m pytest -q

# Frontend unit, E2E & axe-core accessibility suite (Vitest)
npm run test

# Strict TypeScript check + production bundle
npm run build
```

---

## 8. Accessibility & Responsive Design Details

- **Keyboard & Focus Management:** Full Tab/Shift+Tab/Enter/Space support, global `:focus-visible` outlines (`src/index.css`), skip link (`#main-content`), modal focus trapping inside `ApprovalDialog`, `Escape` dismissal without execution, and automatic **focus restoration** back to the triggering element on close.
- **Screen Reader Support:** Semantic `<header>`, `<aside>`, `<main>`, `<footer>`, `<section>` regions, `aria-live="polite"` status region, `role="progressbar"`, and accessible error alerts (`role="alert"`).
- **Responsive Layout:** Adapts across desktop (`360px` sidebar + content grid), tablet (`<= 1024px` single-column stack with auto-height content region), and mobile (`<= 640px` compact padding, wrapping flex controls, `overflow-x: hidden`).

---

## 9. Troubleshooting & Known Limitations

See [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) for detailed step-by-step setup and recovery help.

**Known Limitations:**
1. External paid STT/LLM credentials are not bundled; live backend routes run with built-in deterministic adapters (`MOCK_MODE=true`) unless extended with external keys.
2. Backend session history, SSE replay logs, and approval audit records are stored in process memory (`InMemorySessionRepository` / `ApprovalRepository`).
3. Hardware microphone capture (`MediaRecorder`) and screen sharing (`getDisplayMedia`) depend on host browser device availability and explicit user consent.

---

## 10. Week 4 Verification & CI Results

| Check | Measured Result |
|---|---|
| E2E Normal Flow (`Week4EndToEndAndA11y.test.tsx`) | Passed (`start session` -> `interim/final transcript` -> `reasoning` -> `approval` -> `executeTool` -> `6 of 6 stages completed (100%)`) |
| E2E Rejected Approval (`Week4EndToEndAndA11y.test.tsx`) | Passed (`ApprovalDialog` reject blocks tool execution `executeTool` call count `0`, timeline displays rejection & `Failed` gate) |
| E2E Timeout Recovery (`Week4EndToEndAndA11y.test.tsx`) | Passed (simulated backend timeout -> visible `Failed` / recovery status -> recovers to `6 of 6 (100%)` with zero duplicates & active session retained) |
| Full Frontend Test Suite (`npm run test` in `projects/sde-3-voicebot`) | `Test Files 17 passed (17)`, `Tests 126 passed (126)` (`Vitest 2.1.9`, `jsdom`) |
| Full Backend Test Suite (`pytest -q` in `projects/sde-3-voicebot`) | `370 passed, 1 warning` (`team/sde-3-voicebot` + W6 integrated suite) |
| Automated Accessibility Audit (`axe-core`) | Passed (`0` critical or serious violations on `<App />` and open `<ApprovalDialog />`; pixel `color-contrast` disabled under `jsdom`) |
| TypeScript & `any` Audit (`npx tsc --noEmit` & `src/api/*.ts`) | Passed (`0` errors; `0` `any` types found in `src/api/*.ts`) |
| Production Build (`npm run build` in `projects/sde-3-voicebot`) | Passed (`vite v5.4.21`, `tsc && vite build` exited `0`) |
| Team Integration & Structure Check | Passed (`origin/team/sde-3-voicebot` merged into `feature/w6-frontend-4`; W6 project nested in `projects/sde-3-voicebot/`; team root files preserved) |
| GitHub Actions CI Workflow | Root `.github/workflows/ci.yml` configured with `working-directory: projects/sde-3-voicebot` for `push` & `pull_request` |
