"""
End-to-End Session Pipeline Integration — Week 3 Final Integration.

Connects:
  AudioChunk / Mock Audio -> DeterministicFakeTranscriber + OrderedSegmentAccumulator
  -> Session Transcript -> MockReasoningEngine -> ReasoningResult
  -> ReasoningProposalAdapter -> ProposalService -> ApprovalManager
  -> WorkflowExecutor -> ProgressEvents + AuditEvents -> Session Result

Reuses existing W1/W2/W3/W4 components without duplicating schemas or engines.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Dict, List, Optional
import uuid

_SRC_DIR = str(Path(__file__).resolve().parent.parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from agentic_workflow.proposals import ProposalService, ReasoningProposalAdapter
from agentic_workflow.schemas import ReasoningProposal, WorkflowResult
from src.context.schemas import ContextItem, ContextType, ReasoningRequest, ReasoningResult
from src.reasoning.mock_engine import MockReasoningEngine
from src.repositories.session_repository import InMemorySessionRepository, session_repository
from src.schemas.audio import AudioChunk, AudioFormat
from src.voice_stt.accumulator import OrderedSegmentAccumulator
from src.voice_stt.adapter import STTAdapterConfig
from src.voice_stt.fake_transcriber import DeterministicFakeTranscriber
from src.voice_stt.fixtures import get_fixture


class SessionWorkflowPipeline:
    """Orchestrates the full audio/transcript -> reasoning -> proposal -> approval -> execution flow."""

    def __init__(
        self,
        proposal_service: Optional[ProposalService] = None,
        reasoning_engine: Optional[MockReasoningEngine] = None,
        sessions: Optional[InMemorySessionRepository] = None,
    ):
        self.proposal_service = proposal_service or ProposalService()
        self.adapter = ReasoningProposalAdapter(self.proposal_service)
        self.reasoning_engine = reasoning_engine or MockReasoningEngine()
        self.sessions = sessions or session_repository

    def transcribe_mock_audio(
        self,
        fixture_name: str = "A",
        chunks: Optional[List[AudioChunk]] = None,
    ) -> str:
        """Run deterministic mock STT pipeline on AudioChunks or a named fixture."""
        fixture = get_fixture(fixture_name)
        script = [fixture.expected_transcript] if fixture.expected_transcript else ["Move these files into the archive folder"]
        transcriber = DeterministicFakeTranscriber(script=script, seed=42)
        accumulator = OrderedSegmentAccumulator()

        input_chunks = chunks
        if input_chunks is None:
            total_chunks = sum(max(1, len(s.strip().split())) for s in script)
            input_chunks = [
                AudioChunk(
                    sequence_id=idx,
                    timestamp=idx * 0.1,
                    data=b"\x00\x01" * 160,
                    format=AudioFormat(sample_rate=16000, channels=1, sample_width=2, encoding="pcm_s16le"),
                    metadata={"is_last": idx == total_chunks - 1},
                )
                for idx in range(total_chunks)
            ]

        with transcriber:
            for ch in input_chunks:
                for ev in transcriber.transcribe_chunk(ch):
                    accumulator.ingest_event(ev)

        return accumulator.get_full_transcript().strip()

    def process_session_transcript(
        self,
        session_id: str,
        transcript: Optional[str] = None,
        fixture_name: Optional[str] = None,
        chunks: Optional[List[AudioChunk]] = None,
        context_items: Optional[List[ContextItem]] = None,
        granted_scopes: Optional[List[str]] = None,
        ttl_seconds: Optional[int] = None,
        task_id: str = "task-audit-101",
    ) -> Dict[str, Any]:
        """
        Transcribe (if audio/fixture given), run MockReasoningEngine, convert ReasoningResult
        to a validated ReasoningProposal, and record events/state in the originating session.
        """
        session = self.sessions.get(session_id)

        if transcript is None or not transcript.strip():
            transcript = self.transcribe_mock_audio(
                fixture_name=fixture_name or "A",
                chunks=chunks,
            )

        self.sessions.add_event(
            session_id=session_id,
            event_type="voice_transcription",
            payload={"transcript": transcript},
        )

        req = ReasoningRequest(
            request_id=f"req-{uuid.uuid4().hex[:8]}",
            session_id=session_id,
            user_query=transcript,
            context_items=context_items or [
                ContextItem(
                    item_id=f"ctx-{session_id}-1",
                    context_type=ContextType.DOCUMENT,
                    source="workspace/session_context.txt",
                    content="Workspace context for mock session workflow.",
                )
            ],
            prompt_version="v1.0.0",
        )
        reasoning_result: ReasoningResult = self.reasoning_engine.reason_safe(req)

        self.sessions.add_event(
            session_id=session_id,
            event_type="reasoning_completed",
            payload={
                "request_id": reasoning_result.request_id,
                "status": reasoning_result.status,
                "action_type": reasoning_result.action_type,
                "risk_level": reasoning_result.risk_level.value,
                "requires_approval": reasoning_result.requires_approval,
            },
        )

        proposal: ReasoningProposal = self.adapter.from_reasoning_result(
            reasoning_result=reasoning_result,
            workflow_id=f"wf-{session_id}-{uuid.uuid4().hex[:6]}",
            granted_scopes=granted_scopes,
            task_id=task_id,
            ttl_seconds=ttl_seconds,
            session_id=session_id,
        )

        session.metadata["proposal_id"] = proposal.proposal_id
        session.metadata["workflow_id"] = proposal.workflow_id
        session.metadata["proposal_status"] = proposal.status.value
        session.metadata["approval_status"] = proposal.approval_status.value

        self.sessions.add_event(
            session_id=session_id,
            event_type="proposal_created",
            payload={
                "proposal_id": proposal.proposal_id,
                "workflow_id": proposal.workflow_id,
                "approval_id": proposal.approval_id,
                "status": proposal.status.value,
            },
        )

        return {
            "session_id": session_id,
            "transcript": transcript,
            "reasoning_result": reasoning_result.model_dump(),
            "proposal": proposal.model_dump(),
        }

    def create_session_workflow_proposal(
        self,
        session_id: str,
        steps: List[Dict[str, Any]],
        title: str = "Multi-step Session Workflow",
        description: str = "",
        granted_scopes: Optional[List[str]] = None,
        ttl_seconds: Optional[int] = None,
        workflow_id: Optional[str] = None,
    ) -> ReasoningProposal:
        """Create and validate a multi-step session-owned workflow proposal without executing tools."""
        session = self.sessions.get(session_id)
        wf_id = workflow_id or f"wf-{session_id}-{uuid.uuid4().hex[:6]}"
        proposal = self.proposal_service.create_proposal(
            workflow_id=wf_id,
            steps=steps,
            title=title,
            description=description,
            granted_scopes=granted_scopes,
            ttl_seconds=ttl_seconds,
            session_id=session_id,
        )
        session.metadata["proposal_id"] = proposal.proposal_id
        session.metadata["workflow_id"] = proposal.workflow_id
        session.metadata["proposal_status"] = proposal.status.value
        session.metadata["approval_status"] = proposal.approval_status.value
        self.sessions.add_event(
            session_id=session_id,
            event_type="proposal_created",
            payload={
                "proposal_id": proposal.proposal_id,
                "workflow_id": proposal.workflow_id,
                "approval_id": proposal.approval_id,
                "status": proposal.status.value,
                "step_count": len(proposal.steps),
            },
        )
        return proposal

    def approve_session_proposal(
        self,
        session_id: str,
        proposal_id: str,
        by: str,
        comment: Optional[str] = None,
    ) -> ReasoningProposal:
        session = self.sessions.get(session_id)
        self.proposal_service.verify_session_ownership(proposal_id, session_id)
        prop = self.proposal_service.approve_proposal(proposal_id, by=by, comment=comment)
        session.metadata["proposal_status"] = prop.status.value
        session.metadata["approval_status"] = prop.approval_status.value
        self.sessions.add_event(
            session_id=session_id,
            event_type="proposal_approved",
            payload={"proposal_id": proposal_id, "approved_by": by, "status": prop.status.value},
        )
        return prop

    def reject_session_proposal(
        self,
        session_id: str,
        proposal_id: str,
        by: str,
        comment: Optional[str] = None,
    ) -> ReasoningProposal:
        session = self.sessions.get(session_id)
        self.proposal_service.verify_session_ownership(proposal_id, session_id)
        prop = self.proposal_service.reject_proposal(proposal_id, by=by, comment=comment)
        session.metadata["proposal_status"] = prop.status.value
        session.metadata["approval_status"] = prop.approval_status.value
        self.sessions.add_event(
            session_id=session_id,
            event_type="proposal_rejected",
            payload={"proposal_id": proposal_id, "rejected_by": by, "status": prop.status.value},
        )
        return prop

    def execute_session_proposal(
        self,
        session_id: str,
        proposal_id: str,
        granted_scopes: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        session = self.sessions.get(session_id)
        self.proposal_service.verify_session_ownership(proposal_id, session_id)
        try:
            result: WorkflowResult = self.proposal_service.execute_proposal(
                proposal_id,
                granted_scopes=granted_scopes,
            )
        except Exception:
            # Keep session metadata synchronized even when execution is blocked (e.g. expired/rejected)
            try:
                prop = self.proposal_service.get_proposal(proposal_id)
                session.metadata["proposal_status"] = prop.status.value
                session.metadata["approval_status"] = prop.approval_status.value
            except Exception:
                pass
            raise

        prop = self.proposal_service.get_proposal(proposal_id)
        session.metadata["proposal_status"] = prop.status.value
        session.metadata["approval_status"] = prop.approval_status.value
        session.metadata["execution_state"] = result.final_state.value
        self.sessions.add_event(
            session_id=session_id,
            event_type="workflow_executed",
            payload={
                "proposal_id": proposal_id,
                "workflow_id": result.workflow_id,
                "final_state": result.final_state.value,
                "executed_step_ids": result.executed_step_ids,
            },
        )
        return {
            "session_id": session_id,
            "proposal_id": proposal_id,
            "proposal_status": prop.status.value,
            "result": result.model_dump(),
            "progress_events": [
                e.model_dump()
                for e in self.proposal_service.executor.progress_emitter.get_events(result.workflow_id)
            ],
        }
