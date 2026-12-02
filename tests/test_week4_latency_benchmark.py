"""Tests for Week 4 Days 22-24: Reproducible Latency Benchmarking.

Verifies:
1. Benchmark executes end-to-end without external dependencies or network.
2. Synthetic fixtures are generated deterministically.
3. Percentiles and statistical metrics are calculated mathematically correctly.
4. Empty input samples are handled gracefully without exceptions.
5. All reported metric values are non-negative.
6. JSON results artifact is created and adheres to schema.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from benchmarks.stt_latency_benchmark import (
    compute_metrics,
    compute_percentile,
    generate_benchmark_fixtures,
    run_latency_benchmark,
)
from src.schemas.audio import AudioChunk


class TestLatencyBenchmarkMetrics:
    """Mathematical correctness tests for benchmark metric calculation."""

    def test_compute_percentile_empty_and_single(self) -> None:
        """Verify percentile calculation on empty list and single item."""
        assert compute_percentile([], 50.0) == 0.0
        assert compute_percentile([], 95.0) == 0.0
        assert compute_percentile([42.5], 50.0) == 42.5
        assert compute_percentile([42.5], 99.0) == 42.5

    def test_compute_percentile_known_distribution(self) -> None:
        """Verify p50, p95, p99 on deterministic linear distribution."""
        # Numbers 1 through 100
        data = [float(i) for i in range(1, 101)]
        p50 = compute_percentile(data, 50.0)
        p95 = compute_percentile(data, 95.0)
        p99 = compute_percentile(data, 99.0)

        # For 1..100, median should be 50.5
        assert abs(p50 - 50.5) < 0.1
        # 95th percentile should be ~95.05
        assert abs(p95 - 95.05) < 0.1
        # 99th percentile should be ~99.01
        assert abs(p99 - 99.01) < 0.1

    def test_compute_metrics_empty(self) -> None:
        """Verify compute_metrics handles empty list safely."""
        metrics = compute_metrics([])
        assert metrics["count"] == 0
        assert metrics["mean_ms"] == 0.0
        assert metrics["median_ms"] == 0.0
        assert metrics["p95_ms"] == 0.0
        assert metrics["p99_ms"] == 0.0
        assert metrics["min_ms"] == 0.0
        assert metrics["max_ms"] == 0.0

    def test_compute_metrics_valid_distribution(self) -> None:
        """Verify statistical metrics calculation."""
        samples = [10.0, 20.0, 30.0, 40.0, 50.0]
        metrics = compute_metrics(samples)
        assert metrics["count"] == 5
        assert metrics["mean_ms"] == 30.0
        assert metrics["median_ms"] == 30.0
        assert metrics["min_ms"] == 10.0
        assert metrics["max_ms"] == 50.0
        assert metrics["p95_ms"] >= 45.0


class TestLatencyBenchmarkExecution:
    """Functional tests for benchmark execution."""

    def test_fixture_generation(self) -> None:
        """Verify deterministic synthetic fixtures are generated properly."""
        fixtures = generate_benchmark_fixtures(num_chunks=10, chunk_duration_ms=20.0, sample_rate=16000)
        assert len(fixtures) == 10
        for idx, chunk in enumerate(fixtures):
            assert isinstance(chunk, AudioChunk)
            assert chunk.sequence_id == idx
            assert chunk.format.sample_rate == 16000
            assert len(chunk.data) == 640  # 20ms * 16kHz * 2 bytes = 640 bytes

    def test_benchmark_runs_offline_and_saves_results(self, tmp_path: Path) -> None:
        """Verify benchmark runs with zero external dependencies and writes valid JSON."""
        output_file = tmp_path / "test_benchmark_results.json"
        results = run_latency_benchmark(
            iterations=2,
            chunks_per_iteration=10,
            chunk_duration_ms=20.0,
            output_path=str(output_file),
            quiet=True,
        )

        assert results is not None
        assert "benchmark_metadata" in results
        assert "metrics" in results

        meta = results["benchmark_metadata"]
        assert meta["iterations"] == 2
        assert meta["chunks_per_iteration"] == 10
        assert meta["total_chunks_processed"] == 20
        assert meta["mode"] == "mock_deterministic"
        assert meta["total_wall_time_sec"] >= 0.0

        metrics = results["metrics"]
        required_keys = (
            "chunk_processing_latency",
            "transcription_latency",
            "e2e_chunk_to_transcript_latency",
            "interim_event_latency",
            "finalization_latency",
        )
        for key in required_keys:
            assert key in metrics
            m = metrics[key]
            assert m["count"] >= 0
            assert m["mean_ms"] >= 0.0
            assert m["median_ms"] >= 0.0
            assert m["p95_ms"] >= 0.0
            assert m["min_ms"] >= 0.0
            assert m["max_ms"] >= m["min_ms"]

        # Verify persisted JSON file
        assert output_file.exists()
        with open(output_file, "r", encoding="utf-8") as f:
            persisted = json.load(f)
        assert persisted["benchmark_metadata"]["total_chunks_processed"] == 20

    def test_benchmark_threshold_enforcement(self, tmp_path: Path) -> None:
        """Verify threshold evaluation and strict enforcement behavior."""
        out_pass = tmp_path / "pass.json"
        # 1. Passing threshold (10ms is well above the ~0.1ms software overhead)
        res_pass = run_latency_benchmark(
            iterations=1,
            chunks_per_iteration=5,
            chunk_duration_ms=20.0,
            output_path=str(out_pass),
            quiet=True,
            max_mean_chunk_ms=10.0,
            strict_thresholds=True,
        )
        assert res_pass["benchmark_metadata"]["threshold_passed"] is True
        assert res_pass["benchmark_metadata"]["threshold_max_mean_ms"] == 10.0

        # 2. Strict threshold failure raises RuntimeError
        out_fail = tmp_path / "fail.json"
        with pytest.raises(RuntimeError) as exc_info:
            run_latency_benchmark(
                iterations=1,
                chunks_per_iteration=5,
                chunk_duration_ms=20.0,
                output_path=str(out_fail),
                quiet=True,
                max_mean_chunk_ms=0.0001,
                strict_thresholds=True,
            )
        assert "exceeded threshold" in str(exc_info.value)

        # 3. Non-strict failure records failure without raising exception
        out_warn = tmp_path / "warn.json"
        res_warn = run_latency_benchmark(
            iterations=1,
            chunks_per_iteration=5,
            chunk_duration_ms=20.0,
            output_path=str(out_warn),
            quiet=True,
            max_mean_chunk_ms=0.0001,
            strict_thresholds=False,
        )
        assert res_warn["benchmark_metadata"]["threshold_passed"] is False
