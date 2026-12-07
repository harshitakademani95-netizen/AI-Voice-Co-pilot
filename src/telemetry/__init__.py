"""Telemetry and latency instrumentation package for Workstream W3."""
from src.telemetry.latency_tracker import (
    LatencyTracker,
    PipelineLatencyReport,
    StageTiming,
    compute_latency_statistics,
)

__all__ = [
    "LatencyTracker",
    "PipelineLatencyReport",
    "StageTiming",
    "compute_latency_statistics",
]
