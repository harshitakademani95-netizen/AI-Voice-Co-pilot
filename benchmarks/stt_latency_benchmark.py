r"""Reproducible Latency Benchmarking for Speech-to-Text Subsystem.

Week 4 (Days 22-24) Latency Benchmarking Specification:
- High-resolution timing via monotonic `time.perf_counter()`.
- Deterministic synthetic audio fixtures (zero external audio / paid API keys).
- Measurements in milliseconds:
  - Audio chunk processing latency
  - Adapter transcription latency
  - End-to-end chunk-to-transcript latency
  - Interim event generation latency
  - Finalization latency
  - Total processing duration
- Reports count, mean, median (p50), p95, p99, min, max.
- Outputs human-readable JSON artifact: `benchmarks/results/week4_latency_results.json`.

Usage:
    python benchmarks/stt_latency_benchmark.py
    # or with options:
    python benchmarks/stt_latency_benchmark.py --iterations 5 --chunks 50
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

# Ensure project root and src directory are in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
for p in (str(PROJECT_ROOT), str(SRC_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.audio.pipeline import create_deterministic_chunk
from src.schemas.audio import AudioChunk, AudioFormat
from voice_stt.fake_transcriber import DeterministicFakeTranscriber
from voice_stt.orchestrator import TranscriptionOrchestrator
from voice_stt.schemas import TranscriptEvent


class TimingAdapter(DeterministicFakeTranscriber):
    """Adapter double that records isolated adapter-level transcription latency in milliseconds."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.last_adapter_duration_ms: float = 0.0

    def transcribe_chunk(self, chunk: Any, is_last: bool = False) -> List[TranscriptEvent]:
        t0 = time.perf_counter()
        events = super().transcribe_chunk(chunk, is_last=is_last)
        self.last_adapter_duration_ms = (time.perf_counter() - t0) * 1000.0
        return events


def compute_percentile(data: List[float], percentile: float) -> float:
    """Calculate the p-th percentile of a list of floats using linear interpolation.

    Args:
        data: List of numerical values (ms).
        percentile: Float between 0.0 and 100.0.

    Returns:
        Interpolated percentile value (0.0 if empty).
    """
    if not data:
        return 0.0

    sorted_data = sorted(data)
    n = len(sorted_data)
    if n == 1:
        return float(sorted_data[0])

    k = (n - 1) * (percentile / 100.0)
    f = math.floor(k)
    c = math.ceil(k)

    if f == c:
        return float(sorted_data[int(k)])

    d0 = sorted_data[int(f)] * (c - k)
    d1 = sorted_data[int(c)] * (k - f)
    return round(float(d0 + d1), 4)


def compute_metrics(samples_ms: List[float]) -> Dict[str, Any]:
    """Compute comprehensive statistical metrics across latency samples in milliseconds.

    Args:
        samples_ms: List of measured latency samples in milliseconds.

    Returns:
        Dictionary with count, mean_ms, median_ms, p95_ms, p99_ms, min_ms, max_ms.
    """
    if not samples_ms:
        return {
            "count": 0,
            "mean_ms": 0.0,
            "median_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
        }

    count = len(samples_ms)
    mean_val = sum(samples_ms) / count
    sorted_samples = sorted(samples_ms)

    return {
        "count": count,
        "mean_ms": round(mean_val, 4),
        "median_ms": compute_percentile(sorted_samples, 50.0),
        "p95_ms": compute_percentile(sorted_samples, 95.0),
        "p99_ms": compute_percentile(sorted_samples, 99.0) if count >= 10 else compute_percentile(sorted_samples, 95.0),
        "min_ms": round(sorted_samples[0], 4),
        "max_ms": round(sorted_samples[-1], 4),
    }


def generate_benchmark_fixtures(
    num_chunks: int = 50,
    chunk_duration_ms: float = 20.0,
    sample_rate: int = 16000,
) -> List[AudioChunk]:
    """Generate deterministic synthetic audio chunks for benchmark reproducibility.

    Args:
        num_chunks: Number of sequential chunks to synthesize.
        chunk_duration_ms: Duration per chunk in milliseconds.
        sample_rate: Audio sampling frequency in Hertz.

    Returns:
        List of synthetic AudioChunk instances.
    """
    chunks: List[AudioChunk] = []
    for i in range(num_chunks):
        chunk = create_deterministic_chunk(
            sequence_id=i,
            timestamp=round(i * (chunk_duration_ms / 1000.0), 4),
            amplitude=0.5,
            frequency=440.0,
            duration_ms=chunk_duration_ms,
            sample_rate=sample_rate,
        )
        chunks.append(chunk)
    return chunks


def run_latency_benchmark(
    iterations: int = 5,
    chunks_per_iteration: int = 50,
    chunk_duration_ms: float = 20.0,
    output_path: Optional[str] = "benchmarks/results/week4_latency_results.json",
    quiet: bool = False,
    max_mean_chunk_ms: Optional[float] = None,
    strict_thresholds: bool = False,
) -> Dict[str, Any]:
    """Execute the full high-resolution STT latency benchmark.

    Args:
        iterations: Number of independent benchmark runs.
        chunks_per_iteration: Audio chunks evaluated per run.
        chunk_duration_ms: Audio duration represented by each chunk.
        output_path: Destination JSON path for persisted benchmark evidence.
        quiet: If True, suppress console progress reporting.
        max_mean_chunk_ms: Optional threshold ceiling for mean chunk latency in ms.
        strict_thresholds: If True, raise RuntimeError when threshold is exceeded.

    Returns:
        Dictionary containing all benchmark metrics, metadata, and percentiles.
    """
    if not quiet:
        print("=" * 78)
        print(" STT Latency Benchmark (Week 4, Days 22-24)")
        print(f" Iterations: {iterations} | Chunks/Run: {chunks_per_iteration} | Duration/Chunk: {chunk_duration_ms}ms")
        print(" Mode: Deterministic Offline Mock Provider (time.perf_counter monotonic timing)")
        print("=" * 78)

    fixtures = generate_benchmark_fixtures(
        num_chunks=chunks_per_iteration,
        chunk_duration_ms=chunk_duration_ms,
        sample_rate=16000,
    )

    # Metric collection arrays (all values in milliseconds)
    chunk_processing_latencies: List[float] = []
    transcription_latencies: List[float] = []
    e2e_latencies: List[float] = []
    interim_latencies: List[float] = []
    finalization_latencies: List[float] = []

    # Warm-up run (not recorded)
    warmup_orch = TranscriptionOrchestrator(session_id="benchmark-warmup")
    for idx, c in enumerate(fixtures[:5]):
        warmup_orch.process_chunk(c, is_last=(idx == 4))

    benchmark_start_time = time.perf_counter()

    for it in range(iterations):
        session_id = f"benchmark-session-{it + 1}"
        adapter = TimingAdapter()
        orchestrator = TranscriptionOrchestrator(
            adapter=adapter,
            session_id=session_id,
            min_confidence_threshold=0.50,
        )
        orchestrator.initialize(session_id=session_id)

        for idx, chunk in enumerate(fixtures):
            is_last = (idx == len(fixtures) - 1)

            t0 = time.perf_counter()
            events = orchestrator.process_chunk(chunk, is_last=is_last)
            t1 = time.perf_counter()

            # End-to-end includes full chunk processing through public transcript retrieval
            _ = orchestrator.get_transcript(include_interim=True)
            t2 = time.perf_counter()

            chunk_proc_ms = (t1 - t0) * 1000.0
            adapter_ms = adapter.last_adapter_duration_ms
            e2e_ms = (t2 - t0) * 1000.0

            chunk_processing_latencies.append(chunk_proc_ms)
            transcription_latencies.append(adapter_ms)
            e2e_latencies.append(e2e_ms)

            # Categorize interim vs finalization latency with independent timing
            has_final = any(e.event_type.value in ("final", "finalization") for e in events)
            has_interim = any(e.event_type.value in ("interim", "revision") for e in events)

            if is_last or has_final:
                t_fin_0 = time.perf_counter()
                _ = orchestrator.accumulator.get_full_transcript(include_interim=False)
                fin_overhead_ms = (time.perf_counter() - t_fin_0) * 1000.0
                finalization_latencies.append(chunk_proc_ms + fin_overhead_ms)
            elif has_interim:
                t_int_0 = time.perf_counter()
                _ = orchestrator.accumulator.get_interim_segment()
                int_overhead_ms = (time.perf_counter() - t_int_0) * 1000.0
                interim_latencies.append(chunk_proc_ms + int_overhead_ms)

    total_wall_time_sec = time.perf_counter() - benchmark_start_time

    results: Dict[str, Any] = {
        "benchmark_metadata": {
            "name": "STT Latency Benchmark",
            "workstream": "W2 - Speech-to-Text (Week 4)",
            "mode": "mock_deterministic",
            "disclaimer": "Measured using deterministic mock adapter; reflects local software pipeline overhead only.",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "iterations": iterations,
            "chunks_per_iteration": chunks_per_iteration,
            "total_chunks_processed": iterations * chunks_per_iteration,
            "total_wall_time_sec": round(total_wall_time_sec, 4),
            "unit": "milliseconds",
        },
        "metrics": {
            "chunk_processing_latency": compute_metrics(chunk_processing_latencies),
            "transcription_latency": compute_metrics(transcription_latencies),
            "e2e_chunk_to_transcript_latency": compute_metrics(e2e_latencies),
            "interim_event_latency": compute_metrics(interim_latencies),
            "finalization_latency": compute_metrics(finalization_latencies),
        },
    }

    # Threshold evaluation if configured
    if max_mean_chunk_ms is not None:
        mean_chunk = results["metrics"]["chunk_processing_latency"]["mean_ms"]
        results["benchmark_metadata"]["threshold_max_mean_ms"] = max_mean_chunk_ms
        results["benchmark_metadata"]["threshold_passed"] = bool(mean_chunk <= max_mean_chunk_ms)
        if mean_chunk > max_mean_chunk_ms:
            warn_msg = f"[WARNING] Mean chunk latency {mean_chunk:.3f}ms exceeded threshold {max_mean_chunk_ms:.3f}ms"
            if not quiet:
                print(warn_msg)
            if strict_thresholds:
                raise RuntimeError(warn_msg)

    # Persist results JSON if output_path is specified
    if output_path:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        if not quiet:
            print(f"\n[INFO] Benchmark results saved to: {out_file.resolve()}")

    if not quiet:
        print_console_summary(results)

    return results


def print_console_summary(results: Dict[str, Any]) -> None:
    """Print clean ASCII summary table of benchmark results."""
    meta = results["benchmark_metadata"]
    metrics = results["metrics"]

    print("\n" + "=" * 78)
    print(" BENCHMARK LATENCY SUMMARY (MILLISECONDS)")
    print("=" * 78)
    header = f"{'Metric':<34} | {'Mean':>8} | {'p50':>8} | {'p95':>8} | {'p99':>8} | {'Max':>8}"
    print(header)
    print("-" * 78)

    labels = {
        "chunk_processing_latency": "Chunk Processing Latency",
        "transcription_latency": "Transcription Adapter Latency",
        "e2e_chunk_to_transcript_latency": "End-to-End Latency",
        "interim_event_latency": "Interim Event Latency",
        "finalization_latency": "Finalization Latency",
    }

    for key, label in labels.items():
        m = metrics.get(key, {})
        row = (
            f"{label:<34} | "
            f"{m.get('mean_ms', 0.0):>8.3f} | "
            f"{m.get('median_ms', 0.0):>8.3f} | "
            f"{m.get('p95_ms', 0.0):>8.3f} | "
            f"{m.get('p99_ms', 0.0):>8.3f} | "
            f"{m.get('max_ms', 0.0):>8.3f}"
        )
        print(row)

    print("-" * 78)
    print(f" Total Wall Time: {meta['total_wall_time_sec']}s for {meta['total_chunks_processed']} chunks ({meta['iterations']} iterations)")
    print("=" * 78)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="STT Latency Benchmark (Week 4)")
    parser.add_argument("--iterations", type=int, default=5, help="Number of benchmark iterations (default: 5)")
    parser.add_argument("--chunks", type=int, default=50, help="Chunks per iteration (default: 50)")
    parser.add_argument("--duration-ms", type=float, default=20.0, help="Audio duration per chunk in ms (default: 20.0)")
    parser.add_argument(
        "--output",
        type=str,
        default="benchmarks/results/week4_latency_results.json",
        help="Output path for benchmark results JSON",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress console progress output")
    parser.add_argument(
        "--max-mean-chunk-ms",
        type=float,
        default=None,
        help="Optional threshold ceiling for mean chunk processing latency in ms (mock execution sanity check)",
    )
    parser.add_argument(
        "--strict-thresholds",
        action="store_true",
        help="Raise RuntimeError if threshold ceiling is exceeded",
    )

    args = parser.parse_args()
    run_latency_benchmark(
        iterations=args.iterations,
        chunks_per_iteration=args.chunks,
        chunk_duration_ms=args.duration_ms,
        output_path=args.output,
        quiet=args.quiet,
        max_mean_chunk_ms=args.max_mean_chunk_ms,
        strict_thresholds=args.strict_thresholds,
    )
