"""Health and Readiness response models with accurate OpenAPI examples."""
from datetime import datetime, timezone
from typing import Any, Dict
from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    """Payload returned by the health check endpoint."""
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "status": "healthy",
                    "service": "AI Voice Co-Pilot Backend",
                    "version": "1.0.0",
                    "mock_mode": True,
                    "timestamp": "2026-11-29T22:00:00+00:00",
                }
            ]
        }
    )

    status: str = Field(default="healthy", description="Service health state")
    service: str = Field(..., description="Service identifier")
    version: str = Field(..., description="Service version")
    mock_mode: bool = Field(..., description="Indicates if mock mode is enabled")
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="ISO 8601 UTC timestamp",
    )


class ReadinessResponse(BaseModel):
    """Payload returned by the readiness probe endpoint."""
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "status": "ready",
                    "checks": {
                        "session_repository": "ok",
                        "mock_mode": True,
                        "environment": "development",
                        "audio_module": "healthy",
                        "transcription_module": "healthy",
                        "reasoning_module": "healthy",
                        "workflow_module": "healthy",
                    },
                    "timestamp": "2026-11-29T22:00:00+00:00",
                }
            ]
        }
    )

    status: str = Field(default="ready", description="Readiness state (ready/not_ready)")
    checks: Dict[str, Any] = Field(..., description="Subsystem health checks status")
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="ISO 8601 UTC timestamp",
    )
