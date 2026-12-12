"""
Workstream W3: Context & Reasoning Engine (Week 4 - Day 27)
Latency Instrumentation and Telemetry Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_latency_instrumentation
Description:
    Validates stage-wise latency tracking and telemetry aggregation:
    1. LatencyTracker measures monotonic wall-clock elapsed time in milliseconds.
    2. Exception safety: failure in a stage records duration and failure state safely.
    3. PipelineLatencyReport contains stage breakdown and total pipeline latency.
    4. LLMClientAdapter exposes last_latency_report across prompt construction, LLM, and validation.
    5. compute_latency_statistics calculates min, max, avg, and percentiles correctly.
    6. Non-fragile assertions ensuring robust, flake-free CI execution.
"""

from pathlib import Path
import sys
import time
import unittest

# Ensure project root and src/ are in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.context.schemas import (
    ContextItem,
    ContextType,
    DEFAULT_FRAME_TIMESTAMP,
    ReasoningRequest,
)
from src.reasoning.llm_client import LLMClientAdapter
from src.telemetry.latency_tracker import (
    LatencyTracker,
    PipelineLatencyReport,
    compute_latency_statistics,
    measure_pipeline_iterations,
)


class TestLatencyInstrumentation(unittest.TestCase):
    """Test suite for Day 27 latency instrumentation and telemetry."""

    def test_latency_tracker_measure_stage(self) -> None:
        """LatencyTracker must accurately record elapsed monotonic stage duration in ms."""
        tracker = LatencyTracker()

        with tracker.measure_stage("context_building"):
            time.sleep(0.005)

        with tracker.measure_stage("prompt_construction"):
            time.sleep(0.002)

        report = tracker.get_report(is_mock=True)
        self.assertIsInstance(report, PipelineLatencyReport)
        self.assertIn("context_building", report.stages)
        self.assertIn("prompt_construction", report.stages)
        self.assertGreaterEqual(report.stages["context_building"], 0.0)
        self.assertGreaterEqual(report.stages["prompt_construction"], 0.0)
        self.assertGreaterEqual(report.total_pipeline_ms, 0.0)
        self.assertTrue(report.is_mock)

    def test_latency_tracker_exception_safety(self) -> None:
        """Errors within a measured stage must not prevent recording stage duration."""
        tracker = LatencyTracker()

        with self.assertRaises(ValueError):
            with tracker.measure_stage("failing_stage"):
                time.sleep(0.002)
                raise ValueError("Deliberate test failure")

        self.assertEqual(len(tracker._timings), 1)
        timing = tracker._timings[0]
        self.assertEqual(timing.stage_name, "failing_stage")
        self.assertFalse(timing.is_success)
        self.assertEqual(timing.error_summary, "ValueError")
        self.assertGreaterEqual(timing.duration_ms, 0.0)

    def test_pipeline_latency_report_to_dict(self) -> None:
        """PipelineLatencyReport must serialize cleanly to a dictionary."""
        tracker = LatencyTracker()
        tracker.record_stage("stage_a", 12.345)
        tracker.record_stage("stage_b", 6.789)

        report = tracker.get_report()
        data = report.to_dict()

        self.assertIn("stages", data)
        self.assertIn("total_pipeline_ms", data)
        self.assertEqual(data["stages"]["stage_a"], 12.345)
        self.assertEqual(data["stages"]["stage_b"], 6.789)
        self.assertGreaterEqual(data["total_pipeline_ms"], 12.345 + 6.789)

    def test_llm_client_adapter_records_stage_latencies(self) -> None:
        """LLMClientAdapter.generate must record stage latencies in last_latency_report."""
        adapter = LLMClientAdapter()

        context_item = ContextItem(
            item_id="item-test",
            context_type=ContextType.DOCUMENT,
            source="workspace/deploy.md",
            content="Check deployment status",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_id": "deploy_doc", "source_type": "document"},
        )

        req = ReasoningRequest(
            request_id="req-latency-test",
            session_id="sess-latency-test",
            user_query="What is the current status?",
            context_items=[context_item],
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )

        result = adapter.generate(req)
        self.assertIsNotNone(result)

        # Inspect adapter's last latency report
        report = adapter.last_latency_report
        self.assertIsNotNone(report)
        self.assertIn("prompt_construction", report.stages)
        self.assertIn("llm_adapter", report.stages)
        self.assertIn("output_validation", report.stages)

        for stage, duration in report.stages.items():
            self.assertGreaterEqual(duration, 0.0, f"Stage {stage} had negative duration: {duration}")

        self.assertGreaterEqual(report.total_pipeline_ms, 0.0)

    def test_compute_latency_statistics_empty_and_single(self) -> None:
        """compute_latency_statistics handles empty and single-element sequences gracefully."""
        empty_stats = compute_latency_statistics([])
        self.assertEqual(empty_stats["count"], 0.0)
        self.assertEqual(empty_stats["avg_ms"], 0.0)

        single_stats = compute_latency_statistics([15.5])
        self.assertEqual(single_stats["count"], 1.0)
        self.assertEqual(single_stats["min_ms"], 15.5)
        self.assertEqual(single_stats["max_ms"], 15.5)
        self.assertEqual(single_stats["avg_ms"], 15.5)
        self.assertEqual(single_stats["p50_ms"], 15.5)
        self.assertEqual(single_stats["p90_ms"], 15.5)

    def test_compute_latency_statistics_multi_sample(self) -> None:
        """compute_latency_statistics calculates min, max, avg, and percentiles correctly."""
        samples = [10.0, 20.0, 30.0, 40.0, 50.0]
        stats = compute_latency_statistics(samples)

        self.assertEqual(stats["count"], 5.0)
        self.assertEqual(stats["min_ms"], 10.0)
        self.assertEqual(stats["max_ms"], 50.0)
        self.assertEqual(stats["avg_ms"], 30.0)
        self.assertEqual(stats["p50_ms"], 30.0)
        self.assertGreaterEqual(stats["p95_ms"], stats["p90_ms"])
        self.assertGreaterEqual(stats["p99_ms"], stats["p95_ms"])

    def test_latency_reporting_no_sensitive_leak(self) -> None:
        """Stage names and report dictionary must contain only telemetry identifiers."""
        tracker = LatencyTracker()
        tracker.record_stage("prompt_construction", 5.2)
        report_dict = tracker.get_report().to_dict()

        for key in report_dict["stages"]:
            self.assertNotIn("@", key)
            self.assertNotIn("sk-", key)
            self.assertNotIn("Bearer", key)

    def test_multi_iteration_benchmark_measurements(self) -> None:
        """Multi-iteration real measurement must report all 5 stages, count == N, and min <= p50 <= p95 <= max."""
        adapter = LLMClientAdapter()
        context_item = ContextItem(
            item_id="item-bench",
            context_type=ContextType.DOCUMENT,
            source="config/database.yaml",
            content="Database connection pool configuration: max_connections=25.",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_id": "config/database.yaml", "source_type": "document"},
        )
        req = ReasoningRequest(
            request_id="req-bench",
            session_id="sess-bench",
            user_query="What is max_connections?",
            context_items=[context_item],
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )

        n_runs = 50
        bench = measure_pipeline_iterations(adapter, req, iterations=n_runs, warmup=3)
        self.assertTrue(bench["is_mock"])
        self.assertEqual(bench["iterations"], n_runs)

        expected_stages = (
            "context_build",
            "redaction",
            "prompt_construction",
            "llm_adapter",
            "output_validation",
        )
        self.assertEqual(len(bench["stages"]), len(expected_stages))
        for stage in expected_stages:
            self.assertIn(stage, bench["stages"])
            s = bench["stages"][stage]
            self.assertEqual(s["count"], float(n_runs))
            self.assertGreaterEqual(s["min_ms"], 0.0)
            self.assertLessEqual(s["min_ms"], s["p50_ms"])
            self.assertLessEqual(s["p50_ms"], s["p95_ms"])
            self.assertLessEqual(s["p95_ms"], s["max_ms"])

        total = bench["total_pipeline_ms"]
        self.assertEqual(total["count"], float(n_runs))
        self.assertGreaterEqual(total["min_ms"], 0.0)
        self.assertLessEqual(total["min_ms"], total["p50_ms"])
        self.assertLessEqual(total["p50_ms"], total["p95_ms"])
        self.assertLessEqual(total["p95_ms"], total["max_ms"])


if __name__ == "__main__":
    unittest.main()
