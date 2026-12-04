# Week 4 Regression & CI Verification Guide

**Project:** AI Voice Co-Pilot  
**Workstream:** W2 – Speech-to-Text (SDE 3)  
**Verification Baseline:** **220 Tests Passing** (100% Pass Rate across 20 test modules)

---

## 1. Quick Verification Commands (PowerShell)

### Full Test Suite (220 Tests, ~1.15s execution)
```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

### High-Resolution Latency Benchmark (with CI Threshold Enforcement)
```powershell
.\.venv\Scripts\python.exe benchmarks/stt_latency_benchmark.py --max-mean-chunk-ms 5 --strict-thresholds
```
*(Measures local mock software overhead; exits with code 1 if mean chunk processing latency exceeds 5.0 ms ceiling)*

### Week 3 Full Integration Demo (10 Scenarios)
```powershell
.\.venv\Scripts\python.exe examples/week3_stt_integration_demo.py
```

### Week 4 Final Hardening Demo (10 Scenarios)
```powershell
.\.venv\Scripts\python.exe examples/week4_stt_final_demo.py
```

### Code Formatting & Whitespace Check
```powershell
git diff --check
```

---

## 2. Test Suite Breakdown

The repository test suite consists of **220 automated tests** across 20 functional test modules:

| Test Module | Coverage Area | Test Count | Mock Mode |
| :--- | :--- | :---: | :---: |
| `tests/test_day9_end_to_end.py` | End-to-end basic pipeline flow | 10 | Yes |
| `tests/test_day10_ordering_and_dedup.py` | Chronological ordering & deduplication | 15 | Yes |
| `tests/test_day11_interim_final_reconciliation.py` | Interim hypothesis to final segment reconciliation | 10 | Yes |
| `tests/test_day12_timeout_retries_errors.py` | Timeout handling, bounded retries & error normalization | 15 | Yes |
| `tests/test_day13_audio_preprocessing.py` | Resampling, channel downmixing & peak normalization | 15 | Yes |
| `tests/test_day14_adapter_contract.py` | BaseSTTAdapter contract and lifecycle | 11 | Yes |
| `tests/test_day14_event_contract.py` | TranscriptEvent schema and invariants | 15 | Yes |
| `tests/test_day15_revision_finalization.py` | Sequence-based hypothesis revision & finalization | 15 | Yes |
| `tests/test_day16_session_confidence.py` | Session ID isolation & confidence quarantine | 15 | Yes |
| `tests/test_day17_cancellation.py` | Stream cancellation & resource teardown | 9 | Yes |
| `tests/test_day18_fallback.py` | Automated fallback on quota and network failures | 10 | Yes |
| `tests/test_day19_audio_stt_integration.py` | Week 1 AudioPipeline to STT integration | 10 | Yes |
| `tests/test_day20_backend_event_integration.py` | STT to Week 5 Backend Session Repository integration | 10 | Yes |
| `tests/test_fallback_classification.py` | Error classification models (Task 4/5) | 11 | Yes |
| `tests/test_orchestrator.py` | TranscriptionOrchestrator baseline tests | 10 | Yes |
| **`tests/test_week4_latency_benchmark.py`** | Benchmark metric calculations, percentiles, and offline execution | 6 | Yes |
| **`tests/test_week4_long_session_consistency.py`** | 100+ chunk long-session ordering, deduplication, gaps, and revisions | 7 | Yes |
| **`tests/test_week4_cancellation_consistency.py`** | Cancellation during streaming, late event suppression, interim purging, and concurrent cancellation (`test_08`) | 8 | Yes |
| **`tests/test_week4_logging_redaction.py`** | Zero-leakage redaction of conversational text, card numbers, emails, passwords, and audio payloads | 13 | Yes |
| **`tests/test_week4_regression_fixtures.py`** | Canonical demonstration and resilience fixtures A through F regression | 6 | Yes |
| **Total Test Count** | **Full Repository Test Suite** | **220** | **100% Offline** |

---

## 3. Mock Mode Guarantee

Every test in the repository complies with strict offline development constraints:
1. **Zero External Network Calls:** No HTTP, WebSocket, or gRPC calls are made to remote endpoints.
2. **Zero Paid API Keys:** No cloud credentials (Google Cloud, OpenAI, Deepgram, Azure) are required.
3. **Deterministic Audio Fixtures:** Audio data is generated procedurally via `create_deterministic_chunk()` using mathematical sine and silence waveforms.
4. **Deterministic Transcriber:** `DeterministicFakeTranscriber` guarantees identical output for identical inputs.

---

## 4. Interpreting Latency Benchmark Results

When running `benchmarks/stt_latency_benchmark.py`, the harness records timings using high-resolution monotonic clocks (`time.perf_counter()`).

### Corrected Output Metrics (Captured from `benchmarks/results/week4_latency_results.json`)
```
==============================================================================
 BENCHMARK LATENCY SUMMARY (MILLISECONDS)
==============================================================================
Metric                             |     Mean |      p50 |      p95 |      p99 |      Max
------------------------------------------------------------------------------
Chunk Processing Latency           |    0.075 |    0.066 |    0.112 |    0.244 |    0.590
Transcription Adapter Latency      |    0.053 |    0.045 |    0.084 |    0.202 |    0.511
End-to-End Latency                 |    0.078 |    0.069 |    0.116 |    0.249 |    0.603
Interim Event Latency              |    0.066 |    0.062 |    0.080 |    0.239 |    0.456
Finalization Latency               |    0.095 |    0.086 |    0.125 |    0.282 |    0.600
------------------------------------------------------------------------------
 Total Wall Time: 0.0209s for 250 chunks (5 iterations)
==============================================================================
```

### Metric Definitions & Measurement Intervals
- **Transcription Adapter Latency:** Time spent strictly inside adapter `.transcribe_chunk()`.
- **Chunk Processing Latency:** Complete time inside `orchestrator.process_chunk()` including preprocessing, lock acquisition, adapter transcription, and accumulator dispatch.
- **End-to-End Latency:** Wall time from chunk submission `t0` through public transcript retrieval `t2`.
- **Interim Event Latency:** Time spent processing and inspecting tentative hypothesis updates.
- **Finalization Latency:** Time spent finalizing, deduplicating, binary-sorting, and committing immutable text.
- **p50 (Median):** Typical execution latency.
- **p95 / p99:** Tail latency measuring worst-case jitter from memory allocations and Python bytecode execution.

### Interpretation Guide
- **Budget Compliance:** At 16kHz, a 20ms audio frame has a wall-clock processing budget of $20.0\text{ ms}$. With mean software latency of $0.075\text{ ms}$, the STT software pipeline consumes less than **0.4%** of the available real-time audio budget, leaving 99.6% available for audio capture and future network I/O.
- **Tail Latency Health:** The p99 latency of $0.244\text{ ms}$ proves predictable real-time execution with minimal garbage collection pauses.

---

## 5. CI Workflow Configuration (`.github/workflows/ci.yml`)

The repository CI workflow runs automatically on GitHub Actions:
- **Matrix Platforms:** `ubuntu-latest` and `windows-latest`.
- **Python Versions:** 3.10 and 3.12.
- **Steps:**
  1. Checks out repository.
  2. Sets up Python and caches pip wheels.
  3. Installs package in editable mode with development dependencies (`pip install -e .[dev]`).
  4. Runs full pytest suite (`python -m pytest tests/ -v`).
  5. Executes STT latency micro-benchmark with strict threshold ceiling (`python benchmarks/stt_latency_benchmark.py --max-mean-chunk-ms 5 --strict-thresholds`).
  6. Executes Week 3 and Week 4 demonstrations.
  7. Validates code formatting and whitespace (`git diff --check`).

---

## 6. Submission Packaging & Clean ZIP Hygiene

When packaging the project for final assignment or milestone submission, strict artifact hygiene must be maintained:

### Excluded Artifacts (Governed by `.gitignore`)
The following temporary, virtual environment, and cache artifacts must **never** be included in submission ZIPs:
- Virtual environments: `.venv/`, `venv/`, `env/`
- Test & compiler caches: `.pytest_cache/`, `__pycache__/`, `*.pyc`, `*.pyo`
- Local secrets & live environment files: `.env`, `.env.local`, `credentials.json`
- OS metadata: `.DS_Store`, `Thumbs.db`

### Required Submission Inclusions
The submission ZIP must include:
- `src/`: Complete source code (`src/audio/`, `src/voice_stt/`, `src/models/`, `src/schemas/`)
- `tests/`: All 20 test modules (221 tests)
- `examples/`: Week 3 and Week 4 demonstration scripts
- `benchmarks/`: Benchmark harness and results JSON
- `docs/`: All technical guides, limitations, architecture evidence, and submission reports
- Root configuration: `pyproject.toml`, `README.md`, `.env.example`, `.gitignore`, `.github/`

### Verifying ZIP Cleanliness
To verify an existing submission ZIP before uploading:
```powershell
# Inspect archive contents to confirm zero .venv, .pytest_cache, or __pycache__ entries:
tar -tf week4_submission.zip | Select-String -Pattern "\.venv|\.pytest_cache|__pycache__|\.env$"
```
*(Expected output: No output / empty, confirming clean archive)*
