# Speech-to-Text (STT) Provider Setup & Configuration Guide

**Project:** AI Voice Co-Pilot  
**Workstream:** W2 – Speech-to-Text (SDE 3)  
**Status:** Implemented (Week 4, Days 28–30)  
**Default Mode:** Offline Deterministic Mock (100% local, zero external network or API keys)

---

## 1. STT Subsystem Architecture

The Speech-to-Text subsystem uses a provider-neutral, decoupled pipeline architecture:

```
[Audio Input / Pipeline]
       │ (16kHz, 16-bit mono PCM chunks)
       ▼
[AudioSTTBridge] (src/voice_stt/integration.py)
       │ (monotonic sequencing, deduplication, format validation)
       ▼
[TranscriptionOrchestrator] (src/voice_stt/orchestrator.py)
       ├── Preprocessing (peak normalization, downmixing)
       ├── Timeout Guard & Bounded Retries with Exponential Backoff
       ├── Automatic Fallback Router (Connection / Quota errors)
       └── Thread-Safe Cancellation Guard (RLock synchronized)
       │
       ▼ (delegates chunk transcription)
[STT Adapter] (BaseSTTAdapter subclass)
  ├── Implemented: DeterministicFakeTranscriber (Offline Mock Provider)
  └── Future Extension: Cloud STT Providers (Google Cloud, Deepgram, Whisper)
       │
       ▼ (emits TranscriptEvents: INTERIM, REVISION, FINALIZATION, ERROR)
[OrderedSegmentAccumulator] (src/voice_stt/accumulator.py)
       ├── Chronological Binary Insertion (bisect by timestamps)
       ├── Interim-to-Final Reconciliation
       ├── Duplicate Event & Segment Suppression
       ├── Minimum Confidence Threshold Quarantine
       └── Strict Session ID Isolation
       │
       ▼ (forwards verified transcript events)
[BackendEventStreamBridge] (src/voice_stt/integration.py)
       │
       ▼
[InMemorySessionRepository] (Session Audit Trail & Events)
```

---

## 2. Implemented Providers and Adapters

The repository currently implements the following provider-neutral adapters:

1. **`BaseSTTAdapter` (`src/voice_stt/adapter.py`):**
   - The abstract base class defining the provider contract.
   - Enforces lifecycle methods: `initialize(session_id)`, `transcribe_chunk(chunk, is_last)`, `transcribe_stream(chunks)`, `reset()`, `cancel()`, and `close()`.
   - Manages adapter operational states: `UNINITIALIZED`, `READY`, `PROCESSING`, `ERROR`, and `CLOSED`.
   - Accepts standard configuration via `STTAdapterConfig`.

2. **`DeterministicFakeTranscriber` (`src/voice_stt/fake_transcriber.py`):**
   - The concrete, production-tested mock transcriber used by default throughout the project.
   - Generates deterministic, reproducible `TranscriptEvent` sequences from audio chunk timestamps, waveforms, and scripted vocabularies.
   - Supports canned demonstration fixtures (Fixtures A through F) for predictable integration tests.
   - Supports configurable error injection (`inject_error_at_chunk`) to simulate network failures, quota limits, and timeouts.
   - Requires zero cloud credentials, external networks, or physical microphone hardware.

---

## 3. How Mock Mode Works

Mock mode is the default and only active provider in the repository:

- When `TranscriptionOrchestrator()` is instantiated without an explicit `adapter` parameter, it automatically creates a `DeterministicFakeTranscriber`.
- Audio chunks submitted to `process_chunk()` or `stream_chunks()` are processed deterministically.
- Interim hypotheses, progressive revisions, and finalization events are calculated using monotonic timestamps and hash-based token selection.
- All unit, integration, and performance benchmark tests execute completely offline in mock mode.

---

## 4. Running the Project in Mock Mode

### Running the Full Test Suite (Offline)
```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

### Running the End-to-End Latency Benchmark
```powershell
.\.venv\Scripts\python.exe benchmarks/stt_latency_benchmark.py
```

### Running the Week 3 Demonstration
```powershell
.\.venv\Scripts\python.exe examples/week3_stt_integration_demo.py
```

### Running the Week 4 Final Demonstration
```powershell
.\.venv\Scripts\python.exe examples/week4_stt_final_demo.py
```

---

## 5. Configuring Real Cloud Providers (Future Architecture)

Commercial cloud STT providers (such as Google Cloud Speech-to-Text, Deepgram Nova-2, or OpenAI Whisper API) are integrated by subclassing `BaseSTTAdapter`.

> [!IMPORTANT]
> **Current Repository Status:** No external cloud provider SDK is currently bundled or required in the repository. Mock mode is fully implemented and remains the default.

### Extension Recipe for a Commercial Provider
To add a real cloud provider in a future release:

```python
from voice_stt.adapter import BaseSTTAdapter, STTAdapterConfig, STTAdapterState
from voice_stt.schemas import AudioChunk, TranscriptEvent, TranscriptEventType, TranscriptSegment

class GoogleCloudSTTAdapter(BaseSTTAdapter):
    """Example future commercial adapter for Google Cloud Speech-to-Text."""

    def __init__(self, config: STTAdapterConfig | None = None) -> None:
        super().__init__(config)
        self._client = None

    def initialize(self, session_id: str | None = None) -> None:
        super().initialize(session_id)
        # Initialize Google Cloud Speech client using GOOGLE_APPLICATION_CREDENTIALS
        self._state = STTAdapterState.READY

    def transcribe_chunk(self, chunk: AudioChunk | bytes, is_last: bool = False) -> list[TranscriptEvent]:
        # Stream chunk to cloud API and yield canonical TranscriptEvents
        ...
```

---

## 6. Environment Variables & Runtime Mode

### Current Implementation Status
- **Supported Provider:** Deterministic offline mock mode (`DeterministicFakeTranscriber`) is the **only active and supported provider** in the repository.
- **API Keys:** **Zero cloud API keys or credentials are required.**
- **Runtime Environment Loading:** The application currently requires **zero environment variables** at runtime. All tests, benchmarks, and demonstrations execute 100% self-contained and offline.
- **Provider Selection:** Automatic environment-variable-based cloud provider selection is **not currently implemented**. Subsystem parameters (sample rates, languages, confidence thresholds) are configured directly via Python class constructors.

### Documented Conventions for Future Provider Extensions
When commercial cloud adapters (e.g. Google Cloud, Deepgram, Whisper) are integrated in future releases, the following standard environment variable names serve as the design specification:

| Provider | Environment Variable | Classification | Purpose |
| :--- | :--- | :--- | :--- |
| **System Mode** | `VOICE_STT_MODE` | Documentation Convention | Reserved for future mode switch (`mock` default vs `cloud`) |
| **Google Cloud** | `GOOGLE_APPLICATION_CREDENTIALS` | Future Placeholder | Path to service account JSON key file |
| **Deepgram** | `DEEPGRAM_API_KEY` | Future Placeholder | Deepgram API access token |
| **OpenAI Whisper** | `OPENAI_API_KEY` | Future Placeholder | OpenAI API access token |

> [!CAUTION]
> The environment variables above are **architectural design placeholders only**. The current codebase does not read them or connect to any cloud service. Never commit real credentials, service account JSONs, or `.env` files to Git.

---

## 7. Switching Between Mock and Real Providers

In the orchestrator, providers are decoupled via dependency injection:

```python
from voice_stt.orchestrator import TranscriptionOrchestrator
from voice_stt.fake_transcriber import DeterministicFakeTranscriber

# 1. Default: Offline Mock Mode
orchestrator = TranscriptionOrchestrator()

# 2. Explicit Mock with Custom Script
mock_adapter = DeterministicFakeTranscriber(script=["hello voice assistant"])
orchestrator = TranscriptionOrchestrator(adapter=mock_adapter)

# 3. Future Cloud Adapter with Automated Mock Fallback
# cloud_adapter = GoogleCloudSTTAdapter()
# orchestrator = TranscriptionOrchestrator(
#     adapter=cloud_adapter,
#     enable_fallback=True,  # Automatically falls back to mock on failure
#     fallback_adapter=DeterministicFakeTranscriber(),
# )
```

---

## 8. Automated Fallback Resilience

The orchestrator includes automatic fallback routing to preserve user sessions during upstream provider failures:

1. **Trigger Conditions:**
   - Network connection errors (`ConnectionError`, `ConnectionRefusedError`, socket timeout).
   - Upstream rate limits or quota exhaustion (HTTP 429, `QUOTA_EXCEEDED`, `RATE_LIMITED`).
   - Service outages (HTTP 503, `SERVICE_UNAVAILABLE`).
2. **Fallback Execution:**
   - Primary adapter retries up to `max_retries` with exponential backoff.
   - If retries are exhausted and error matches `is_supported_fallback_error()`, orchestrator automatically activates `DeterministicFakeTranscriber`.
   - Credentials in telemetry are redacted using `sanitize_error_message()`.
   - Audio processing continues offline without dropping session state or corrupting transcript ordering.
3. **Excluded Errors:**
   - Client validation errors (`STTValidationError`, `INVALID_PAYLOAD`) and programming errors are never forwarded to fallback.

---

## 9. Running Tests Without Credentials

Every test in the test suite (`tests/test_*.py`) executes with zero external dependencies:

```powershell
# Run all 208 tests offline
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

All network sockets, hardware audio inputs, and cloud transcribers are mocked or deterministically synthesized.

---

## 10. Troubleshooting Common Configuration Issues

| Error / Symptom | Root Cause | Solution |
| :--- | :--- | :--- |
| `STTValidationError: Confidence threshold must be a finite float in range [0.0, 1.0]` | Invalid `min_confidence_threshold` passed to orchestrator or accumulator. | Ensure threshold is between `0.0` and `1.0` (default is `0.50`). |
| `OrchestratorClosedError: Cannot process audio on a closed TranscriptionOrchestrator` | `process_chunk()` called after `orchestrator.close()`. | Call `initialize()` or create a fresh orchestrator instance for the new session. |
| `OrchestratorCancelledError: Transcription operation was cancelled` | `process_chunk()` called after `orchestrator.cancel()`. | Reset orchestrator with `orchestrator.reset()` before processing new audio. |
| `AudioError: Sample rate mismatch` | Input audio chunk sample rate does not match configured expected sample rate (16000 Hz). | Use `AudioPreprocessor` to resample audio chunks to 16 kHz before ingestion. |
