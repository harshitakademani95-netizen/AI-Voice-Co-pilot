# Audio & VAD PRD + SDD Follow-up Audit

## Scope and verdict

Baseline: `ba029efb99687b197ad1eb29240959d27bbb7a48`

Working branch: `codex/fix-audio-vad`
Scope: Audio & VAD changes in this feature working copy, plus the shared voice API boundary.

**Verdict: NOT READY FOR COMPLETE PRODUCT INTEGRATION.** The browser capture path, VAD handoff, local Whisper adapter, versioned transcription route, and browser speech interruption are implemented. Context Engine and AI routes are called through their existing typed contracts but are not implemented in this backend tree. Real hardware and real Whisper inference were not executable in this environment, so the live path remains unverified.

## Original findings and corrections

| Original audit finding | Correction | Files changed | Evidence and tests | PRD / SDD result | Remaining limitation |
|---|---|---|---|---|---|
| Microphone was a synthetic `MockAudioDevice`; UI permission was simulated. | Added browser `getUserMedia` permission prompt and `MediaRecorder` capture. Audio remains in memory, is capped at 15 MiB, and device tracks release on stop, cancel, mute, error, or unmount. | `src/audio/browserCapture.ts`, `src/hooks/useMicrophone.ts`, `src/components/MicrophoneControl/MicrophoneControl.tsx`, `src/App.tsx` | Browser capture, permission-denial, cap, and hook tests; UI suite 47/47. | PRD FR-VOICE-001 and privacy: **implemented; hardware unverified**. SDD Voice Intelligence: **partial**. | Browser capture needs HTTPS or localhost. Tests use mocked MediaRecorder; no physical microphone was available. |
| Captured audio did not traverse the existing VAD pipeline. | Versioned transcription route decodes the in-memory browser payload, forms the existing 20 ms `AudioChunk`s, and sends them through `AudioPipeline` / VAD / `AudioTranscriptionBridge`. | `src/routes/voice.py`, `src/app.py` | Route integration tests and OpenAPI route test; new route/adapter tests 7/7. | PRD FR-VOICE-003 and SDD microphone → VAD → STT flow: **implemented in code**. | The live decoder and real samples were not exercised because PyAV and a microphone were unavailable. |
| Transcription used only `DeterministicFakeTranscriber`. | Added `LocalWhisperAdapter` implementing `BaseSTTAdapter`; it decodes in-memory PCM/WAV/WebM, preserves session and event sequence, serializes model inference, and returns redacted retryable failures. Added an optional dependency file and environment configuration. | `src/voice_stt/whisper_adapter.py`, `requirements-whisper.txt`, `src/routes/voice.py`, `docs/AUDIO_LIVE_INTEGRATION.md` | Adapter contract, error, PCM decode and route tests: 7/7. | PRD FR-VOICE-002 and SDD Speech-to-Text handoff: **implemented; real inference unverified**. | `faster-whisper` and PyAV are absent here. A real model load/transcription and latency measurement were not run. First model use may download weights. |
| No production transcription HTTP path existed. | Added `POST /api/v1/voice/transcribe` using the already defined typed request fields (`session_id`, `audio_data`, `format`) and documented response fields. It validates base64, payload size, and session existence. | `src/routes/voice.py`, `src/app.py`, `src/api/apiClient.ts` | OpenAPI path/schema test, live-client request test, invalid payload/session tests. | PRD FR-VOICE-002; SDD API-first design: **voice contract implemented**. | Live HTTP + real model was not exercised. No API key is needed for local Whisper; model weights/runtime are still required. |
| API client used mock responses even outside mock mode. | Non-mock transcription, context, and chat methods now call the existing `/api/v1/voice/transcribe`, `/api/v1/context`, and `/api/v1/ai/chat` contracts. Transcription has a 120-second timeout and structured failures. Mock methods remain available. | `src/api/apiClient.ts`, `src/test/ApiClient.test.tsx` | Mock and live request-shape tests; frontend suite 47/47. | SDD API communication: **voice path implemented; context/chat dependencies remain**. | `/api/v1/context` and `/api/v1/ai/chat` are absent from this backend tree and belong to other workstreams. End-to-end reasoning cannot pass until those services are integrated. |
| Interrupt changed only UI activity state. | Main response playback uses browser `SpeechSynthesis`; interrupt calls `speechSynthesis.cancel()` and releases any microphone capture. | `src/App.tsx`, `src/hooks/useMicrophone.ts` | Existing UI interrupt test passes; full UI suite 47/47. | PRD FR-VOICE-004/005: **browser playback and cancellation implemented**. | No physical browser audio playback test was run; a future desktop/backend TTS provider should expose the same cancellation boundary. |
| Privacy and reliability evidence covered mock processing only. | Added in-memory capture and a hard byte cap; the transcription route decodes via memory buffers and writes no submitted audio file. Existing deterministic mocks remain untouched. | `src/audio/browserCapture.ts`, `src/routes/voice.py`, `docs/AUDIO_LIVE_INTEGRATION.md` | Existing privacy suite passed within the full run. New route tests verify processing without filesystem fixtures. | PRD privacy and SDD fail-safe: **partial**. | Real runtime/model dependencies were not available for an OS-level file/network observation. The configured model cache stores model weights, not user audio. |

## Requirement matrix

| Requirement | Status | Evidence | Remaining work |
|---|---|---|---|
| PRD FR-VOICE-001 authorized input | **PARTIAL** | Browser `getUserMedia`, explicit permission prompt, track cleanup; browser tests. | Test on supported browsers and a physical microphone. |
| PRD FR-VOICE-002 STT | **PARTIAL** | Local Whisper adapter and API route; fake-model adapter tests. | Install `requirements-whisper.txt`, load a real local model and transcribe real speech. |
| PRD FR-VOICE-003 request completion | **PASS in code** | Real payload is chunked and passed through existing VAD; end-of-speech flush is wired. | Validate thresholds with recorded/live speech and noisy environments. |
| PRD FR-VOICE-004 interrupt | **PARTIAL** | Browser speech playback is cancelled by the control. | Verify audible interruption in a real browser. |
| PRD FR-VOICE-005 voice response | **PARTIAL** | Browser `SpeechSynthesis` speaks the response. | Confirm product ownership and replace behind the same interface if shared TTS is required. |
| PRD FR-VOICE-006 visual states | **PASS in code** | Local capture state follows MediaRecorder; backend state remains exposed. | Verify visual state while using physical hardware. |
| PRD privacy / no audio disk writes | **PARTIAL** | In-memory capture, bounded payload, `BytesIO` decode, existing privacy tests. | Observe the configured runtime and confirm deployment network/storage policy. |
| SDD modular Voice Intelligence / VAD / STT | **PASS in code** | Browser capture → audio route → existing chunk/VAD pipeline → bridge → adapter. | Hardware and local model run remain unverified. |
| SDD session/correlation IDs | **PASS in code** | Route enforces session existence and passes session/correlation IDs through pipeline and bridge. | Confirm distributed headers in a deployed multi-service run. |
| SDD `POST /api/context` | **PARTIAL / dependency** | Client posts through the existing `ContextRequest` shape to `/api/v1/context`. | Context Engine owner must provide the route and agreed response in this backend. No duplicate endpoint was added. |
| SDD orchestrator / approval boundary | **PARTIAL / dependency** | Voice route does not execute tools; app calls typed chat contract. | Verify the other teams’ live reasoning and approval APIs. |

## Test results

| Category | Command | Result |
|---|---|---|
| Full Python regression suite (mock/unit/integration tests) | `python -m pytest projects/sde-3-voicebot/tests/ -q` | **464 passed, 1 failed** on one run. Failure was `test_missing_csrf_token_returns_403` with Windows `ConnectionAbortedError [WinError 10053]`. Rerunning that exact test alone passed. Do not treat the full suite as an all-pass run. |
| New local Whisper adapter + voice route tests | `python -m pytest projects/sde-3-voicebot/tests/test_voice_route.py projects/sde-3-voicebot/tests/test_whisper_adapter.py -q` | **7 passed**. These use an injected fake model; they do not prove real inference. |
| Frontend unit tests | `npm.cmd test -- --reporter=dot` | **47 passed** across 10 test files. Capture APIs are mocked in tests. |
| Frontend production build | `npm.cmd run build` | **Passed** (`tsc` and Vite build). |
| Whitespace check | `git diff --check` | **Passed**. |
| Physical microphone / real model / measured live latency | Not available in this environment | **Not run**. `faster_whisper` and `av` are not installed; no hardware capture was exercised. |

`npm ci` reported 10 dependency advisories in the existing frontend dependency tree (4 moderate, 3 high, 3 critical). Dependency versions were left unchanged because this task targets Audio & VAD behavior and changing the lockfile would broaden scope.

## Scores

Scores are evidence-weighted estimates for the Audio & VAD workstream. Mock-only passes do not count as proof of hardware or provider operation. Team-owned Context Engine, AI reasoning and broader tool implementation are not credited to the individual Audio & VAD completion score.

| Measure | Score | Basis |
|---|---:|---|
| Week 1–4 Audio & VAD implementation | **80%** | Existing schemas/VAD/lifecycle retained; browser capture and Whisper route added; live hardware/model and full-suite stability remain unverified. |
| Applicable PRD compliance | **70%** | Core voice behaviors now have implementations; authorized real capture, real STT inference, live interruption and privacy deployment behavior lack hardware/runtime verification. |
| SDD architecture compliance | **72%** | Audio→VAD→STT and versioned voice API are present; Context Engine/chat endpoints remain external dependencies. |
| Week 1 | **95%** | Schemas, chunking and tests remain intact; no new gaps identified. |
| Week 2 | **82%** | Browser capture, permission handling and existing VAD flow; physical device behavior not tested. |
| Week 3 | **78%** | Session and correlation propagation plus STT bridge; live context/orchestrator integration remains incomplete. |
| Week 4 | **75%** | Bounded capture, cleanup and regression coverage; no live stress or capture-to-transcription profiling. |

## Remaining tasks before integration acceptance

1. Install the optional Whisper dependencies and run the local adapter against an actual model and speech sample; record capture-to-transcription latency separately from synthetic profiler results.
2. Test browser permission grant/denial, device removal/reconnect, stop, mute, cancellation, long capture and audible interruption with a physical microphone.
3. Integrate the Context Engine’s `/api/v1/context` endpoint and the AI chat endpoint from their owning teams; then run a real transcript → context → response flow.
4. Re-run the full Python suite until a clean all-pass run is obtained; investigate the intermittent Windows socket abort if it recurs.
5. Confirm deployment transport/authentication policy before pointing `VITE_API_BASE_URL` at a non-local service.

## Final integration correction addendum

This addendum supersedes older counts and session findings above.

- Live mode now creates and activates a backend session, stores the returned ID, shares concurrent/in-flight creation, verifies an existing active session before reuse, closes sessions on end/reset, and creates a new one after expiry/end. The voice route returns 404 for missing IDs, 410 for expired sessions, and 409 for sessions that are not active.
- `docs/AUDIO_CONTEXT_ENGINE_HANDOFF.md` records the conflicting existing request/response examples and typed client fields. No context endpoint or processing was added; Context Engine owner confirmation and implementation remain required.
- Current test evidence: Python `python -m pytest -q` **467 passed**; frontend `npm.cmd test -- --run` **51 passed in 11 files**; `npm.cmd run build` **passed**. The CSRF test passed alone and in the full suite. The previously observed Windows socket abort did not recur.
- Current model evidence: Python 3.14.6 is installed; `faster_whisper` and `av` are absent; no speech sample is checked into this project. No WebM decoder run, real Whisper model load, or real inference was performed.
- Current microphone evidence: browser capture/permission/cleanup behavior is covered by mocked MediaRecorder and mocked `getUserMedia` tests. No physical microphone session or audible playback/interruption was verified.
- Updated estimates: Week 1–4 Audio & VAD implementation **84%**; applicable PRD compliance **74%**; SDD architecture compliance **77%**. These are evidence-weighted estimates, not measured test coverage or integration readiness. Real microphone/model checks and the Context Engine endpoint/schema remain open.
