"""Pydantic schemas and domain models for Human-in-the-Loop File Actions and Approvals."""
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ApprovalRequestCreate(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "sess-prod-001",
                "action_type": "move_files",
                "risk_level": "C",
                "parameters": {"source": "/data/incoming/*.pdf", "destination": "/data/archive/"},
                "ttl_seconds": 300,
            }
        }
    )
    session_id: str = Field(..., description="Active session identifier")
    action_type: str = Field(..., description="Target operation, e.g. 'move_files' or 'controlled_file_ops'")
    risk_level: str = Field(default="C", description="PRD Risk Category: A, B, C, or D")
    parameters: Dict[str, Any] = Field(default_factory=dict, description="Parameters for the proposed tool action")
    ttl_seconds: int = Field(default=300, ge=10, le=3600, description="Approval validity in seconds (default 5m)")


class ApprovalRecord(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "approval_id": "appr-a1b2c3d4",
                "session_id": "sess-prod-001",
                "action_type": "move_files",
                "risk_level": "C",
                "parameters": {"source": "/data/incoming/*.pdf", "destination": "/data/archive/"},
                "status": "pending",
                "created_at": "2026-11-29T20:00:00Z",
                "expires_at": "2026-11-29T20:05:00Z",
                "resolved_at": None,
                "resolved_by": None,
                "rejection_reason": None,
            }
        }
    )
    approval_id: str = Field(..., description="Unique approval identifier")
    session_id: str = Field(..., description="Session identifier")
    action_type: str = Field(..., description="Proposed tool action")
    risk_level: str = Field(..., description="PRD Risk Category")
    parameters: Dict[str, Any] = Field(default_factory=dict)
    status: ApprovalStatus = Field(default=ApprovalStatus.PENDING)
    created_at: str = Field(...)
    expires_at: str = Field(...)
    resolved_at: Optional[str] = None
    resolved_by: Optional[str] = None
    rejection_reason: Optional[str] = None


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "user_id": "supervisor_admin",
                "reason": "Verified file paths and destination permissions.",
            }
        }
    )
    user_id: str = Field(default="user_local", description="Authorizing user identifier")
    reason: Optional[str] = Field(None, description="Optional decision notes")


class ToolExecuteRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "session_id": "sess-prod-001",
                "tool_name": "move_files",
                "parameters": {"source": "/data/incoming/*.pdf", "destination": "/data/archive/"},
                "approval_id": "appr-a1b2c3d4",
            }
        },
    )
    session_id: str = Field(..., description="Active session identifier")
    tool_name: str = Field(..., description="Target tool name")
    parameters: Dict[str, Any] = Field(default_factory=dict, description="Tool-specific arguments")
    approval_id: Optional[str] = Field(None, description="Approval token for Category C or D actions")


class ToolExecuteResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "execution_id": "exec-9f8e7d6c",
                "tool_name": "move_files",
                "status": "completed",
                "result": {"files_moved": ["report_q1.pdf", "report_q2.pdf", "report_summary.docx"], "destination": "/data/archive/"},
                "requires_approval": True,
            }
        }
    )
    execution_id: str = Field(...)
    tool_name: str = Field(...)
    status: str = Field(..., description="'completed', 'failed', or 'approval_required'")
    result: Dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = Field(False)

