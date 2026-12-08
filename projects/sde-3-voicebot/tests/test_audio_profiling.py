"""
Automated Unit Tests for Audio & VAD Performance and Memory Profiler (Week 4, D22-D24).
"""

import unittest
from src.audio.profiler import AudioPipelineProfiler, LatencyMetric, MemoryMetric


class TestAudioProfiling(unittest.TestCase):
    """Verifies that performance and memory profiling executes with valid metrics and within real-time budgets."""

    @classmethod
    def setUpClass(cls):
        cls.profiler = AudioPipelineProfiler(warmup_iterations=10)

    def test_vad_latency_within_budget(self):
        """VAD processing latency must remain under 5.0 milliseconds (25% of 20ms frame)."""
        metric = self.profiler.profile_vad_latency(iterations=100)
        self.assertIsInstance(metric, LatencyMetric)
        self.assertGreater(metric.sample_count, 0)
        self.assertGreater(metric.min_us, 0.0)
        self.assertLess(metric.p99_us, 5000.0, "VAD P99 latency exceeded 5.0ms budget")
        self.assertLess(metric.mean_us, 2000.0, "VAD mean latency exceeded 2.0ms")

    def test_chunk_processing_latency_within_realtime_budget(self):
        """Chunk processing must execute well within the 20ms (20,000 µs) frame budget."""
        metric = self.profiler.profile_chunk_processing_latency(iterations=100)
        self.assertIsInstance(metric, LatencyMetric)
        self.assertLess(metric.p99_us, 10000.0, "Chunk processing P99 exceeded 10ms")
        self.assertLess(metric.median_p50_us, 2000.0, "Median chunk processing exceeded 2.0ms")

    def test_speech_start_and_end_event_latencies(self):
        """Both speech-start and speech-end event generation must execute under 5.0ms."""
        start_metric = self.profiler.profile_speech_start_latency(iterations=50)
        end_metric = self.profiler.profile_speech_end_latency(iterations=50)
        self.assertGreater(start_metric.sample_count, 0)
        self.assertGreater(end_metric.sample_count, 0)
        self.assertLess(start_metric.p95_us, 5000.0)
        self.assertLess(end_metric.p95_us, 5000.0)

    def test_stt_handoff_and_end_to_end_latency(self):
        """Mock transcription handoff and full end-to-end pipeline must satisfy 20ms frame budget."""
        stt_metric = self.profiler.profile_transcription_handoff_latency(iterations=50)
        e2e_metric = self.profiler.profile_end_to_end_latency(iterations=50)
        self.assertIsInstance(stt_metric, LatencyMetric)
        self.assertIsInstance(e2e_metric, LatencyMetric)
        self.assertLess(stt_metric.mean_us, 1000.0)
        self.assertLess(e2e_metric.p99_us, 20000.0)

    def test_memory_profiling_bounded_and_leak_free(self):
        """Verify bounded memory across normal, extended, cancelled, reconnection, and repeated sessions."""
        scenarios = self.profiler.profile_all_memory_scenarios(normal_chunks=50, extended_chunks=200)
        self.assertEqual(len(scenarios), 5)
        for m in scenarios:
            self.assertIsInstance(m, MemoryMetric)
            self.assertTrue(m.buffer_bounded, f"Unbounded memory in scenario: {m.scenario_name}")
            self.assertLess(m.peak_kb, 5000.0, f"Peak memory too high in {m.scenario_name}: {m.peak_kb}")


if __name__ == "__main__":
    unittest.main()
