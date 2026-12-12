"""
Workstream W3: Context & Reasoning Engine (Week 4 - Day 27)
Telemetry and Pipeline Latency Tracking Module

Author: Amruta A J (Team SDE 3)
Module: src.telemetry.latency_tracker
Description:
    Lightweight, deterministic latency instrumentation for the W3 Context & Reasoning pipeline.
    Tracks actual elapsed wall-clock monotonic timestamps (via time.perf_counter) across:
    - Context building
    - Observation processing
    - Prompt construction
    - Reasoning
    - LLM adapter execution
    - Total pipeline execution
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
import math
import time
from typing import Any, Dict, Generator, List, Optional, Sequence, Tuple


@dataclass
class StageTiming:
    """Represents the elapsed duration of a single pipeline stage."""
    stage_name: str
    duration_ms: float
    start_time: float
    end_time: float
    is_success: bool = True
    error_summary: Optional[str] = None


@dataclass
class PipelineLatencyReport:
    """Aggregated latency report across all measured pipeline stages."""
    stages: Dict[str, float] = field(default_factory=dict)
    total_pipeline_ms: float = 0.0
    is_mock: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert report to dictionary summary."""
        return {
            "stages": dict(self.stages),
            "total_pipeline_ms": round(self.total_pipeline_ms, 3),
            "is_mock": self.is_mock,
            "metadata": dict(self.metadata),
        }


class LatencyTracker:
    """
    Lightweight, exception-safe stage timer for the W3 reasoning pipeline.
    Uses monotonic time.perf_counter for actual elapsed durations.
    """

    def __init__(self, clock_fn: Optional[Any] = None):
        self._clock_fn = clock_fn or time.perf_counter
        self._timings: List[StageTiming] = []
        self._total_start: float = self._clock_fn()

    @contextlib.contextmanager
    def measure_stage(self, stage_name: str) -> Generator[None, None, None]:
        """
        Context manager measuring actual elapsed monotonic time for a named stage.
        Guarantees that errors or exceptions do not prevent recording the stage duration.
        """
        start = self._clock_fn()
        is_success = True
        err_msg = None
        try:
            yield
        except Exception as exc:
            is_success = False
            # Record error type without leaking raw sensitive context
            err_msg = f"{type(exc).__name__}"
            raise
        finally:
            end = self._clock_fn()
            duration_ms = max(0.0, (end - start) * 1000.0)
            self._timings.append(
                StageTiming(
                    stage_name=stage_name,
                    duration_ms=round(duration_ms, 4),
                    start_time=start,
                    end_time=end,
                    is_success=is_success,
                    error_summary=err_msg,
                )
            )

    def record_stage(self, stage_name: str, duration_ms: float, is_success: bool = True) -> None:
        """Manually record a stage duration in milliseconds."""
        now = self._clock_fn()
        self._timings.append(
            StageTiming(
                stage_name=stage_name,
                duration_ms=max(0.0, round(float(duration_ms), 4)),
                start_time=now,
                end_time=now,
                is_success=is_success,
            )
        )

    def get_report(self, is_mock: bool = True) -> PipelineLatencyReport:
        """Construct a final PipelineLatencyReport from recorded stages."""
        stages_dict: Dict[str, float] = {}
        for t in self._timings:
            stages_dict[t.stage_name] = t.duration_ms

        total_elapsed = max(0.0, (self._clock_fn() - self._total_start) * 1000.0)
        # Total pipeline is either the outer elapsed time or sum of stages if larger
        stages_sum = sum(stages_dict.values())
        final_total = max(total_elapsed, stages_sum)

        return PipelineLatencyReport(
            stages=stages_dict,
            total_pipeline_ms=round(final_total, 3),
            is_mock=is_mock,
        )

    def summary(self) -> Dict[str, Any]:
        """Return a structured summary dict."""
        return self.get_report().to_dict()


def compute_latency_statistics(latencies: Sequence[float]) -> Dict[str, float]:
    """
    Calculate standard latency summary statistics (min, max, avg, percentiles)
    over a sequence of non-negative latency measurements in milliseconds.
    """
    if not latencies:
        return {
            "count": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "avg_ms": 0.0,
            "p50_ms": 0.0,
            "p90_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
        }

    sorted_vals = sorted(float(x) for x in latencies)
    n = len(sorted_vals)

    def percentile(p: float) -> float:
        if n == 1:
            return sorted_vals[0]
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return sorted_vals[int(k)]
        # pyrefly: ignore[unnecessary-type-conversion]
        d0 = sorted_vals[int(f)] * (c - k)
        # pyrefly: ignore[unnecessary-type-conversion]
        d1 = sorted_vals[int(c)] * (k - f)
        return d0 + d1

    return {
        "count": float(n),
        "min_ms": round(sorted_vals[0], 3),
        "max_ms": round(sorted_vals[-1], 3),
        "avg_ms": round(sum(sorted_vals) / n, 3),
        "p50_ms": round(percentile(0.50), 3),
        "p90_ms": round(percentile(0.90), 3),
        "p95_ms": round(percentile(0.95), 3),
        "p99_ms": round(percentile(0.99), 3),
    }


def run_instrumented_pipeline(
    adapter: Any,
    request: Any,
    context_builder: Optional[Any] = None,
) -> Tuple[Any, PipelineLatencyReport]:
    """
    Execute the full W3 pipeline (context_build -> redaction -> prompt_construction ->
    llm_adapter -> output_validation) with per-stage perf_counter instrumentation.
    """
    from src.context.bounded_builder import BoundedContextBuilder
    from src.core.security import redact_sensitive_text

    builder = context_builder or BoundedContextBuilder()
    tracker = LatencyTracker()

    with tracker.measure_stage("context_build"):
        bounded_items = builder.build_context(
            user_query=request.user_query,
            context_items=request.context_items,
        )

    with tracker.measure_stage("redaction"):
        safe_query = redact_sensitive_text(request.user_query)
        safe_items = [
            item.model_copy(update={"content": redact_sensitive_text(item.content)})
            for item in bounded_items
        ]
        prepared_request = request.model_copy(
            update={"user_query": safe_query, "context_items": safe_items}
        )

    result = adapter.generate(prepared_request)
    adapter_report = adapter.last_latency_report
    if adapter_report is None:
        raise RuntimeError("adapter.last_latency_report was not populated by generate()")

    for stage in ("prompt_construction", "llm_adapter", "output_validation"):
        tracker.record_stage(stage, adapter_report.stages[stage])

    return result, tracker.get_report(is_mock=adapter_report.is_mock)


def measure_pipeline_iterations(
    adapter: Any,
    request: Any,
    iterations: int = 50,
    warmup: int = 3,
    context_builder: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Execute N real measured iterations (after warmup runs) through the full 5-stage
    instrumented pipeline, collecting monotonic perf_counter stage and total timings
    for mock-mode benchmarking.
    """
    if iterations < 1:
        raise ValueError("iterations must be >= 1")
    if warmup < 0:
        raise ValueError("warmup must be >= 0")

    from src.context.bounded_builder import BoundedContextBuilder

    builder = context_builder or BoundedContextBuilder()

    for _ in range(warmup):
        run_instrumented_pipeline(adapter, request, context_builder=builder)

    stage_names = (
        "context_build",
        "redaction",
        "prompt_construction",
        "llm_adapter",
        "output_validation",
    )
    stage_samples: Dict[str, List[float]] = {name: [] for name in stage_names}
    total_samples: List[float] = []

    for _ in range(iterations):
        _, report = run_instrumented_pipeline(adapter, request, context_builder=builder)
        for stage in stage_names:
            stage_samples[stage].append(float(report.stages[stage]))
        total_samples.append(float(report.total_pipeline_ms))

    return {
        "is_mock": True,
        "warmup": warmup,
        "iterations": iterations,
        "stages": {
            stage: compute_latency_statistics(samples)
            for stage, samples in stage_samples.items()
        },
        "total_pipeline_ms": compute_latency_statistics(total_samples),
    }
