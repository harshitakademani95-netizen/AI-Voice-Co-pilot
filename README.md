# AI-Voice-Co-pilot
An AI-powered voice assistant that understands spoken commands and answers user queries using artificial intelligence. It uses speech recognition and text-to-speech technology to enable natural voice-based interactions.

---

# Speech-to-Text Subsystem (W2 – Speech-to-Text)

> **Engineer:** Disha D K (SDE 3)<br>
> **Workstream:** W2 – Speech-to-Text (Weeks 2, 3 & 4, Days 8–30)<br>
> **Current Branch:** `feature/w2-speech-to-text-2`<br>
> **Test Status:** 221 / 221 Tests Passing (100% Pass Rate across 20 test modules)

---

## 1. Overview & Architecture

The Speech-to-Text subsystem provides an enterprise-grade, fault-tolerant orchestration and preprocessing engine. It accepts continuous audio streams from authentic or simulated audio sources, standardizes format contracts (16 kHz, 16-bit mono linear PCM), transcribes speech through real-time adapters or deterministic test doubles, reconciles out-of-order and revised hypotheses, guarantees privacy via zero-leakage redacted logging, and dispatches structured event streams into the backend session repository.

### End-to-End Architectural Flow

```
[Audio Pipeline] (W1 Authentic)
   ├── MockAudioDevice / Physical Mic
   ├── AudioLifecycleController (RUNNING/PAUSED/STOPPED)
   ├── BoundedAudioBuffer (Capacity=100 chunks, Ring Drop Policy)
   └── MockVAD (Speech Detection & Event Transitions)
            │  AudioChunk (PCM 16kHz, mono, sequence_id, timestamps)
            ▼
[AudioSTTBridge] (Integration Layer)
   ├── Duplicate Chunk Suppression
   ├── Monotonic Sequence Tracking & Session ID Enrichment
   ├── Safe Metadata Logging (safe_chunk_log_data)
   └── Lifecycle Cancellation Synchronization
            │
            ▼
[TranscriptionOrchestrator] (W2/W3/W4 Engine)
   ├── Audio Preprocessing (Resample, Downmix, Peak Normalization)
   ├── Primary STT Adapter (DeterministicFakeTranscriber / Future Cloud Provider)
   ├── Fault-Tolerant Fallback Switch (Mock Provider Fallback on 429/503/Network)
   ├── Thread-Safe Cooperative Cancellation Guard (threading.RLock)
   ├── Bounded Retries with Exponential Backoff
   ├── Zero-Leakage Logging Filter (RedactingLoggingFilter)
   └── Confidence Threshold Guard (Default: 0.50)
            │  TranscriptEvents (INTERIM / REVISION / FINALIZATION / ERROR)
            ▼
[OrderedSegmentAccumulator] (Reconciliation & Ordering)
   ├── Multi-Level Deduplication (Event ID, Segment ID, Audio Boundaries)
   ├── Chronological Arrival Reordering (Binary Insertion via bisect)
   ├── Hypothesis Replacement (Interim/Revision superseded by Finalization)
   ├── Speculative State Purge on Cancel (Atomic clear_interim)
   ├── Defensive Low-Confidence Quarantine (< 0.50 quarantined)
   └── Safe Diagnostic Telemetry (safe_event_log_data)
            │
            ▼
[BackendEventStreamBridge] (W5 Event Dispatch)
   ├── Canonical STT-to-Backend Event Mapping
   ├── Fault Isolation & Duplicate Emission Suppression
   └── InMemorySessionRepository (SSE & Event Audit Trail)
```

---

## 2. Core Capabilities: Week 2 through Week 4 Evolution

| Capability | Week 2 Foundation (Days 8–14) | Week 3 Resilience (Days 15–21) | Week 4 Hardening (Days 22–30) |
|---|---|---|---|
| **Audio Processing** | Stereo downmix, linear resampling, peak normalize | Integration with authentic W1 `AudioPipeline` and bounded buffer | Deterministic 20ms frame slicing; safe chunk metadata extraction |
| **Event Schemas** | `INTERIM`, `FINAL`, `STREAM_COMPLETED`, `ERROR` | Added `REVISION` (hypothesis update) and `FINALIZATION` (commit) | Standardized contracts; verified against canonical fixtures A–F |
| **Session Isolation** | Basic session ID tagging | Strict validation (non-empty); cross-session rejection | Session ID preservation across cancellation and fallback |
| **Confidence Scoring** | Confidence score capture | Configurable threshold (`0.50`); low-confidence quarantine | Defensive isolation preserving clean committed transcripts |
| **Cancellation** | Timeout-based worker thread termination | Cooperative in-flight cancellation (`cancel()`), interim purge | Thread-safe `threading.RLock()` synchronization; late event suppression |
| **Fault Resilience** | Bounded retries with exponential backoff | Automatic fallback on HTTP 429 quota, connection loss, or 503 | Fallback cancellation guards; credential sanitization |
| **Logging Security** | Standard unredacted debug logging | Basic secret masking in error messages | Universal `RedactingLoggingFilter`; transcript and audio bytes omitted |
| **Performance** | Basic manual wall-clock measurements | End-to-end integration latency checks | High-resolution micro-benchmark (`time.perf_counter()`); percentiles |
| **Long Sessions** | Short single-phrase testing | Multi-chunk synthetic streaming | Sustained 100+ chunk testing; gap resilience; memory containment |
| **Test Baseline** | 106 tests passing | 180 tests passing | **220 tests passing** (100% pass rate, 0 failures, 0 skips) |

---

## 3. Week 4 Subsystem Hardening

### A. High-Resolution Latency Micro-Benchmarking
- Implemented in `benchmarks/stt_latency_benchmark.py` using monotonic `time.perf_counter()`.
- Measures isolated, non-overlapping performance metrics across 250 audio chunks:
  - **Chunk Processing Latency:** Mean $0.075\text{ ms}$ (complete orchestrator pipeline overhead).
  - **Transcription Adapter Latency:** Mean $0.053\text{ ms}$ (isolated adapter `.transcribe_chunk()` call).
  - **End-to-End Latency:** Mean $0.078\text{ ms}$ (chunk ingestion through public transcript retrieval).
  - **Interim Event Latency:** Mean $0.066\text{ ms}$ (interim hypothesis generation and inspection).
  - **Finalization Latency:** Mean $0.095\text{ ms}$ (deduplication, chronological binary insertion, and commit).
- **Limitation Disclaimer:** Benchmarks reflect local Python CPU software overhead in mock mode ($< 0.1\text{ ms}$). Real cloud providers (Google Cloud STT, Deepgram) will introduce network round-trip latency ($100-300\text{ ms}$).

### B. Long-Session Consistency (100+ Chunks)
- Verified in `tests/test_week4_long_session_consistency.py` (7 tests).
- **Chronological Stability:** Segments inserted via `bisect` maintain strict `(start_time, end_time)` monotonicity across continuous streams.
- **Duplicate Suppression:** Repeated audio chunks are detected and suppressed without truncating or corrupting subsequent speech.
- **Sequence Gap Resilience:** Network packet dropouts creating sequence gaps (e.g. chunks 0–1, then 5–6, then 12) are handled cleanly without phantom words.
- **Memory Containment:** On segment finalization, `_interim_segment` is atomically reset to `None`, bounding memory growth.

### C. Thread-Safe Cancellation & Concurrency Protection
- Implemented in `src/voice_stt/orchestrator.py` using `threading.RLock()`.
- Verified in `tests/test_week4_cancellation_consistency.py` (8 tests).
- Preempts in-flight chunk generators, purges active interim hypotheses, preserves committed historical finals, and suppresses late adapter events.
- Added `test_08_concurrent_cancellation_during_adapter_execution` using deterministic `threading.Event` barriers without arbitrary sleeps.

### D. Zero-Leakage Redacted Logging
- Implemented in `src/voice_stt/logging_utils.py`.
- **Architectural Guarantee:** Raw transcript text and raw audio bytes are never passed into log messages.
  - `safe_event_log_data()` replaces transcript text with `text_length`.
  - `safe_chunk_log_data()` replaces raw audio byte buffers with `byte_length`.
- **Credential Masking:** `RedactingLoggingFilter` automatically scrubs `sk-...` API keys, Bearer tokens, passwords, and hex byte dumps.
- Verified in `tests/test_week4_logging_redaction.py` (13 tests) using realistic conversational, card-number, email, password, and synthetic byte canary tests.

### E. Canonical Named Fixture Regression
- Implemented in `tests/test_week4_regression_fixtures.py` (6 tests).
- Reuses all canonical Week 2 demonstration fixtures (A through F) from `voice_stt.fixtures`:
  - **Fixture A:** Normal multi-segment transcript.
  - **Fixture B:** Interim-to-final progressive lifecycle.
  - **Fixture C:** Out-of-order chunk arrival reordering.
  - **Fixture D:** Duplicate delivery suppression.
  - **Fixture E:** Invalid payload rejection and accumulator isolation.
  - **Fixture F:** Simulated provider failure and clean pipeline reset recovery.

---

## 4. Error Models & API Specifications

Two complementary error envelopes serve distinct architectural layers:
1. **`STTErrorDetail` (`src/voice_stt/schemas.py`):**
   Internal STT domain error model conforming to API Specifications (doc 04, Section 5). Used for transcript events, orchestrator telemetry, and accumulator error history. Includes automatic credential masking for API keys (`sk-...`) and bearer tokens.
2. **`ErrorPayload` (`src/models/error.py`):**
   W5 Backend HTTP REST API typed response envelope. Bridges domain STT errors to public HTTP clients via `ErrorPayload.from_stt_error()`.

---

## 5. Installation & Execution Guide

### Local Virtual Environment Setup
```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Install in editable mode with development dependencies
pip install -e .[dev]
```

### Environment Configuration
Copy the provided template to `.env` (mock mode is enabled by default):
```powershell
Copy-Item .env.example .env
```

---

## 6. Running Demonstrations & Benchmarks

### High-Resolution Latency Micro-Benchmark
```powershell
.\.venv\Scripts\python.exe benchmarks/stt_latency_benchmark.py
```

### Week 4 Final Hardening Demo (10 Scenarios)
Demonstrates audio chunk ingestion, interim generation, revision, finalization, session isolation, low-confidence quarantine, cancellation, mock fallback, safe redacted logging, and stream completion:
```powershell
.\.venv\Scripts\python.exe examples/week4_stt_final_demo.py
```

### Week 3 Full Integration Demo (10 Scenarios)
Demonstrates authentic audio pipeline capture, VAD transitions, and backend repository event streaming:
```powershell
.\.venv\Scripts\python.exe examples/week3_stt_integration_demo.py
```

---

## 7. Running the Test Suite

Execute the complete **221-test** test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

Or for concise summary output:
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### Test Suite Breakdown (221 Tests Total)

| Test Module | Coverage Area | Tests | Status |
|---|---|:---:|:---:|
| `test_day9_end_to_end.py` | End-to-end basic pipeline flow | 10 | PASS |
| `test_day10_ordering_and_dedup.py` | Chronological sorting & deduplication | 15 | PASS |
| `test_day11_interim_final_reconciliation.py` | Interim-to-final hypothesis replacement | 10 | PASS |
| `test_day12_timeout_retries_errors.py` | Bounded retries, timeouts & errors | 15 | PASS |
| `test_day13_audio_preprocessing.py` | Downmix, linear resampling & normalize | 15 | PASS |
| `test_day14_adapter_contract.py` | STT adapter lifecycle contracts | 11 | PASS |
| `test_day14_event_contract.py` | Transcript event schemas & serialization | 15 | PASS |
| `test_orchestrator.py` | Base orchestrator unit verification | 10 | PASS |
| `test_day15_revision_finalization.py` | Revision & Finalization event flow | 15 | PASS |
| `test_day16_session_confidence.py` | Session isolation & confidence quarantine | 15 | PASS |
| `test_day17_cancellation.py` | In-flight cancellation & state cleanup | 9 | PASS |
| `test_day18_fallback.py` | Quota & network provider fallback | 10 | PASS |
| `test_day19_audio_stt_integration.py` | Authentic audio pipeline to STT bridge | 10 | PASS |
| `test_day20_backend_event_integration.py` | STT to backend session repository bridge | 10 | PASS |
| `test_fallback_classification.py` | Structured fallback & error classification | 11 | PASS |
| `test_week4_latency_benchmark.py` | Benchmark math, percentiles, and execution | 7 | PASS |
| `test_week4_long_session_consistency.py` | 100+ chunk long-session consistency | 7 | PASS |
| `test_week4_cancellation_consistency.py` | Cancellation, late events & concurrency | 8 | PASS |
| `test_week4_logging_redaction.py` | Redacted logging & zero-leakage security | 13 | PASS |
| `test_week4_regression_fixtures.py` | Canonical fixtures A through F regression | 6 | PASS |
| **Total Test Count** | **Full Project Test Suite** | **221** | **100% PASS** |

---

## 8. Continuous Integration & Technical Documentation

- **CI Workflow:** `.github/workflows/ci.yml` (automated GitHub Actions matrix on Ubuntu and Windows across Python 3.10 and 3.12).
- **Provider Setup & Extension Guide:** [docs/STT_PROVIDER_SETUP.md](docs/STT_PROVIDER_SETUP.md)
- **Known Limitations & Technical Analysis:** [docs/STT_KNOWN_LIMITATIONS.md](docs/STT_KNOWN_LIMITATIONS.md)
- **Regression Verification Guide:** [docs/WEEK4_REGRESSION_GUIDE.md](docs/WEEK4_REGRESSION_GUIDE.md)
- **Week 4 Final Submission Report:** [docs/WEEK4_FINAL_SUBMISSION.md](docs/WEEK4_FINAL_SUBMISSION.md)
- **Week 4 Hardening Evidence:** [docs/WEEK4_HARDENING_EVIDENCE.md](docs/WEEK4_HARDENING_EVIDENCE.md)
- **Pull Request Summary:** [docs/WEEK4_PULL_REQUEST_SUMMARY.md](docs/WEEK4_PULL_REQUEST_SUMMARY.md)
