# Speech-to-Text (STT) Known Limitations & Architectural Analysis

**Project:** AI Voice Co-Pilot  
**Workstream:** W2 – Speech-to-Text (SDE 3)  
**Status:** Implemented & Verified (Week 4, Days 28–30)  
**Verification Baseline:** 208 Tests Passing (100% Pass Rate)

---

## 1. Executive Summary

This document details verified limitations, architectural trade-offs, and technical debt items in the Speech-to-Text subsystem as of Week 4. Each item explains the technical reality, its practical impact, whether it is currently tested, and the required future work for Week 5 and beyond.

---

## 2. Verified Subsystem Limitations

### 2.1 Mock Provider Latency vs. Real Cloud Latency
- **What it is:** The benchmark harness (`benchmarks/stt_latency_benchmark.py`) measures pipeline execution overhead using `DeterministicFakeTranscriber`.
- **Practical Impact:** The measured latency ($< 0.1\text{ ms}$ mean, $0.35\text{ ms}$ p99) reflects local Python CPU overhead (chunking, bisect insertion, deduplication, and event dispatch). In production with a remote cloud provider (Google Cloud STT, Deepgram, Azure Speech), end-to-end latency will be dominated by network round-trip time (typically $100\text{ ms} - 300\text{ ms}$) and remote inference time.
- **Tested:** Tested across 250 chunks in `tests/test_week4_latency_benchmark.py`.
- **Future Work:** When cloud adapters are implemented, introduce an asynchronous network timing probe that benchmarks network jitter and WebSocket ping-pong latency independently from software accumulator overhead.

### 2.2 Cooperative Cancellation Boundaries
- **What it is:** Cancellation in `TranscriptionOrchestrator.cancel()` operates cooperatively via atomic flags (`self._is_cancelled`) synchronized by `threading.RLock()`.
- **Practical Impact:** Cooperative cancellation halts chunk ingestion and event dispatch at Python function boundaries. However, if an underlying third-party C-extension, native library, or synchronous network socket is blocked in an un-interruptible I/O call, cancellation will only take effect once that blocking call returns or raises a socket timeout.
- **Tested:** Tested in `tests/test_week4_cancellation_consistency.py` (8 tests), including mid-stream cancellation, late event suppression, and thread-safe cancellation during active adapter execution (`test_08`).
- **Future Work:** For network adapters in Week 5, ensure all network sockets use non-blocking I/O or strict socket-level timeouts ($< 2.0\text{ s}$) so that cooperative cancellation never waits indefinitely for a stalled socket.

### 2.3 Ephemeral In-Memory Session Storage
- **What it is:** The backend session repository (`InMemorySessionRepository` in `src/repositories/session_repository.py`) stores events in process memory.
- **Practical Impact:** If the application process crashes, restarts, or scales across multiple worker nodes, all active session transcripts, state transitions, and audit logs stored in the repository are lost.
- **Tested:** Tested in `tests/test_day20_backend_event_integration.py` and `examples/week3_stt_integration_demo.py`.
- **Future Work:** Replace or supplement `InMemorySessionRepository` with persistent storage (e.g., PostgreSQL, SQLite, or Redis) in Week 5 for persistent session recovery.

### 2.4 Deterministic Rule-Based Mock VAD
- **What it is:** The mock Voice Activity Detection (`MockVAD` in `src/audio/vad.py`) relies on deterministic energy thresholds, amplitude cutoffs, and sequential chunk rules rather than a deep learning acoustic model.
- **Practical Impact:** While deterministic VAD is ideal for CI/CD and predictable tests, it cannot distinguish human speech from ambient non-stationary acoustic noise (e.g., keyboard clicks, background chatter, HVAC rumble) in real-world environments.
- **Tested:** Tested in `tests/test_day19_audio_stt_integration.py`.
- **Future Work:** In Week 5, evaluate integrating a lightweight neural VAD model (such as Silero VAD or WebRTC VAD) as an optional production provider while retaining `MockVAD` as the deterministic test fixture.

### 2.5 Long-Session Memory Retention (`_arrival_history`)
- **What it is:** `OrderedSegmentAccumulator` retains an audit list `self._arrival_history` recording every received event for diagnostics, telemetry, and debugging. In addition, `_seen_event_ids` and `_seen_segment_ids` are retained for deduplication.
- **Practical Impact:** For typical sessions (up to several thousand chunks / 10–30 minutes), memory overhead is negligible ($< 5\text{ MB}$). However, in an unbounded continuous stream spanning hours (100,000+ chunks), these collections grow monotonically at $O(N)$ memory complexity.
- **Why Unilateral Eviction Was Not Applied in Week 4:**
  - Evicting from `_seen_event_ids` could cause legitimate duplicate suppression to fail if an out-of-order retransmission arrives after its ID is evicted.
  - Test suites (`test_orchestrator_summary_reports_telemetry` and `test_01_hundred_chunk_session_chronological_ordering`) assert on complete history telemetry.
- **Tested:** Tested across 100+ chunks in `tests/test_week4_long_session_consistency.py` (7 tests).
- **Future Work (Proposed Safe Compaction for Week 5):**
  - Implement a configurable maximum history capacity (`max_history_records: int = 5000`).
  - When capacity is exceeded, compact the oldest records into aggregate metrics (`events_evicted_count`, `oldest_retained_timestamp`) while retaining the most recent sliding window for deduplication.

### 2.6 Multi-Thread Synchronization
- **What it is:** `TranscriptionOrchestrator` uses `threading.RLock()` to synchronize `cancel()` and event dispatch in `process_chunk()`.
- **Practical Impact:** In multi-threaded environments, if a worker thread is executing `process_chunk()` while a control thread calls `cancel()`, the lock guarantees that events returned by the adapter are suppressed and not committed into the accumulator.
- **Tested:** Tested in `test_08_concurrent_cancellation_during_adapter_execution` using `threading.Event` barriers without arbitrary sleeps.
- **Future Work:** For full multi-threaded or distributed deployment across multiple audio worker processes, evaluate process-safe IPC queues (e.g. multiprocessing or Celery) rather than single-process thread locks.

### 2.7 Logging Privacy: Structural Omission vs. Regex Redaction & Developer Responsibility
- **What it is:** The logging subsystem in `src/voice_stt/logging_utils.py` provides defense-in-depth privacy protection:
  1. **Structural Logging Safeguards (Primary Protection):** The pipeline explicitly extracts safe structural metadata (`safe_event_log_data()`, `safe_chunk_log_data()`). User-spoken transcript text (`segment.text`), raw audio byte waveforms (`chunk.data`, `pcm_data`), and provider payloads are completely omitted at the logging call site.
  2. **Sensitive-Key & Token Redaction (Secondary Defense):** The `RedactingLoggingFilter` automatically regex-masks known credential formats (e.g., `sk-...`, `Bearer ...`, API keys, passwords) and error message markers in unformatted logs.
  3. **Developer Responsibility Limitation:** A generic regular expression filter cannot reliably identify or sanitize arbitrary natural-language conversation (e.g., "Meeting Dr. Smith at 3 PM"). Therefore, transcript privacy is guaranteed by structural omission and strict developer discipline never to pass raw transcript text or audio buffers to logger calls.
- **Tested:** Verified across 13 dedicated automated tests in `tests/test_week4_logging_redaction.py`.
- **Future Work:** In Week 5, evaluate an automated AST linter or pre-commit hook that statically prevents `logger.*(..., segment.text)` or `logger.*(..., chunk.data)` expressions anywhere in the codebase.

---

## 3. Summary Matrix

| Limitation Area | Current State | Production Risk | Tested in Suite? | Remediation Target |
| :--- | :--- | :--- | :---: | :--- |
| **Provider Latency** | Mock only ($< 0.1\text{ ms}$) | High (Network adds $100-300\text{ ms}$) | Yes | Week 5 (Cloud Adapter + Network Probe) |
| **Cancellation Scope** | Cooperative (`RLock` synchronized) | Low (Dependent on socket timeouts) | Yes | Week 5 (Socket-level non-blocking timeouts) |
| **Session Persistence** | `InMemorySessionRepository` | High (Data lost on process crash) | Yes | Week 5 (Persistent database storage) |
| **VAD Accuracy** | Deterministic energy threshold | Medium (False positives on background noise) | Yes | Week 5 (Neural Silero VAD) |
| **Memory Growth** | $O(N)$ audit history | Low for $< 1\text{ hr}$; Medium for $> 4\text{ hrs}$ | Yes | Week 5 (Sliding-window history compaction) |
| **Concurrency** | `threading.RLock` | Low (Thread-safe on single process) | Yes | Week 5 (Multi-process IPC if scaled horizontally) |
