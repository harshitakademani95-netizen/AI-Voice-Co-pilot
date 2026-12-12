"""
Workstream W3: Context & Reasoning Engine (Week 4 - Day 26)
Consent Propagation and Revocation Enforcement Unit Tests

Author: Amruta A J (Team SDE 3)
Module: tests.test_consent_propagation
Description:
    Validates end-to-end consent enforcement across the entire Context & Reasoning pipeline:
    1. Default-deny capture gate in OptInCaptureAdapter.
    2. Buffer and pending context purge upon withdraw_consent().
    3. BoundedContextBuilder exclusion of screen context when consent is revoked.
    4. MockReasoningEngine filtering of screen context when consent is revoked.
    5. LLMClientAdapter refusal to process screen context without active consent.
    6. Complete prevention of cache or stale context reuse after revocation.
"""

from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest

# Ensure project root and src/ are in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (_SRC_DIR, _PROJECT_ROOT):
    p_str = str(p)
    if p_str not in sys.path:
        sys.path.insert(0, p_str)

from src.context.capture_adapter import (
    CaptureConfig,
    CapturePermissionError,
    OptInCaptureAdapter,
)
from src.context.bounded_builder import BoundedContextBuilder, BoundedContextConfig
from src.context.schemas import (
    ContextItem,
    ContextType,
    DEFAULT_FRAME_TIMESTAMP,
    ReasoningRequest,
)
from src.reasoning.llm_client import LLMClientAdapter
from src.reasoning.mock_engine import MockReasoningEngine


class TestConsentPropagation(unittest.TestCase):
    """Test suite for Day 26 consent propagation and revocation enforcement."""

    def setUp(self) -> None:
        self.now = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.adapter = OptInCaptureAdapter(
            datetime_clock_fn=lambda: self.now,
            config=CaptureConfig(max_frame_age_seconds=600.0, reject_duplicates=True),
        )

    def test_default_deny_capture_gate(self) -> None:
        """Capture adapter must default to denied and raise CapturePermissionError on capture."""
        self.assertFalse(self.adapter.is_opted_in)
        with self.assertRaises(CapturePermissionError):
            self.adapter.capture_frame(
                active_app="Editor",
                window_title="code.py",
                visible_text="def test(): pass",
                captured_at=self.now,
            )

    def test_consent_revocation_purges_context_buffer(self) -> None:
        """Withdrawing consent must immediately purge buffered frames and block future captures."""
        self.adapter.opt_in()
        self.assertTrue(self.adapter.is_opted_in)
        frame = self.adapter.capture_frame(
            active_app="Terminal",
            window_title="bash",
            visible_text="git status",
            captured_at=self.now,
        )
        self.assertIsNotNone(frame)
        self.assertEqual(len(self.adapter.pending_frames), 1)

        # Withdraw consent
        self.adapter.withdraw_consent()
        self.assertFalse(self.adapter.is_opted_in)
        self.assertEqual(len(self.adapter.pending_frames), 0)

        # Subsequent capture attempt fails
        with self.assertRaises(CapturePermissionError):
            self.adapter.capture_frame(
                active_app="Terminal",
                window_title="bash",
                visible_text="git log",
                captured_at=self.now,
            )

    def test_bounded_builder_drops_screen_context_when_consent_revoked(self) -> None:
        """BoundedContextBuilder must drop screen items and mark drop_reason as consent_revoked."""
        # Simulated consent verifier returning False (consent revoked)
        builder = BoundedContextBuilder(
            config=BoundedContextConfig(token_budget=500),
            consent_verifier=lambda: False,
        )

        screen_item = ContextItem(
            item_id="screen-item-1",
            context_type=ContextType.SCREEN,
            source="screen",
            content="Sensitive window text",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_ref": "window_001"},
        )
        doc_item = ContextItem(
            item_id="doc-item-1",
            context_type=ContextType.DOCUMENT,
            source="docs/readme.md",
            content="Public documentation text",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_ref": "docs/readme.md"},
        )

        bounded_items, report = builder.build_context_with_report(
            user_query="summarize documentation",
            context_items=[screen_item, doc_item],
        )

        # Document item must be retained, screen item must be dropped
        item_ids = [item.item_id for item in bounded_items]
        self.assertIn("doc-item-1", item_ids)
        self.assertNotIn("screen-item-1", item_ids)

        # Verify drop report lists consent_revoked
        dropped_map = {r["item_id"]: r["reason"] for r in report}
        self.assertIn("screen-item-1", dropped_map)
        self.assertEqual(dropped_map["screen-item-1"], "consent_revoked")

    def test_bounded_builder_admits_screen_context_when_consent_granted(self) -> None:
        """BoundedContextBuilder must include screen items when consent is verified active."""
        builder = BoundedContextBuilder(
            config=BoundedContextConfig(token_budget=500),
            consent_verifier=lambda: True,
        )

        screen_item = ContextItem(
            item_id="screen-item-ok",
            context_type=ContextType.SCREEN,
            source="screen",
            content="Active workspace terminal",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_ref": "window_002"},
        )

        bounded_items, report = builder.build_context_with_report(
            user_query="inspect screen",
            context_items=[screen_item],
        )
        self.assertEqual(len(bounded_items), 1)
        self.assertEqual(bounded_items[0].item_id, "screen-item-ok")
        self.assertEqual(len(report), 0)

    def test_mock_reasoning_engine_filters_screen_context_on_revocation(self) -> None:
        """MockReasoningEngine must ignore screen context when consent is revoked."""
        engine = MockReasoningEngine(consent_verifier=lambda: False)

        screen_item = ContextItem(
            item_id="screen-secret",
            context_type=ContextType.SCREEN,
            source="screen",
            content="API endpoint url: https://api.internal/v1",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_id": "screen_snapshot", "source_type": "screen"},
        )

        req = ReasoningRequest(
            request_id="req-revocation-test",
            session_id="sess-revocation-test",
            user_query="What is the internal API endpoint?",
            context_items=[screen_item],
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )

        result = engine.reason(req)

        # Engine must not cite the screen context item
        cited_ids = [s.source_id for s in result.sources]
        self.assertNotIn("screen_snapshot", cited_ids)
        self.assertNotIn("screen-secret", cited_ids)

    def test_llm_client_adapter_rejects_screen_context_on_revocation(self) -> None:
        """LLMClientAdapter must raise CapturePermissionError if screen context is passed without active consent."""
        adapter = LLMClientAdapter(consent_verifier=lambda: False)

        screen_item = ContextItem(
            item_id="screen-item",
            context_type=ContextType.SCREEN,
            source="screen",
            content="Terminal output",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_id": "term", "source_type": "screen"},
        )
        doc_item = ContextItem(
            item_id="doc-item",
            context_type=ContextType.DOCUMENT,
            source="workspace",
            content="hello",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_id": "readme", "source_type": "document"},
        )

        req_with_screen = ReasoningRequest(
            request_id="req-with-screen",
            session_id="sess-with-screen",
            user_query="hello",
            context_items=[screen_item],
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )

        # Passing screen item when consent is revoked must fail immediately
        with self.assertRaises(CapturePermissionError):
            adapter.generate(req_with_screen)

        # Passing only doc items when consent is revoked must succeed
        req_without_screen = ReasoningRequest(
            request_id="req-without-screen",
            session_id="sess-without-screen",
            user_query="hello",
            context_items=[doc_item],
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )
        result = adapter.generate(req_without_screen)
        self.assertIsNotNone(result)

    def test_no_stale_cache_leak_after_revocation(self) -> None:
        """Ensures dynamic consent checks immediately take effect without stale cached state."""
        consent_state = {"active": True}
        verifier = lambda: consent_state["active"]

        builder = BoundedContextBuilder(consent_verifier=verifier)
        screen_item = ContextItem(
            item_id="screen-dynamic",
            context_type=ContextType.SCREEN,
            source="screen",
            content="Dynamic screen observation",
            timestamp=DEFAULT_FRAME_TIMESTAMP,
            metadata={"source_ref": "dyn_screen"},
        )

        # First run: active consent -> included
        items1, _ = builder.build_context_with_report(user_query="status", context_items=[screen_item])
        self.assertEqual(len(items1), 1)

        # Withdraw consent dynamically
        consent_state["active"] = False

        # Second run: immediate drop, zero cache leakage
        items2, report2 = builder.build_context_with_report(user_query="status", context_items=[screen_item])
        self.assertEqual(len(items2), 0)
        dropped_map = {r["item_id"]: r["reason"] for r in report2}
        self.assertEqual(dropped_map.get("screen-dynamic"), "consent_revoked")

    def test_integrated_pipeline_consent_gating(self) -> None:
        """End-to-end integration: consent revocation propagates across adapter, builder, and LLM adapter."""
        capture = OptInCaptureAdapter(datetime_clock_fn=lambda: self.now)
        builder = BoundedContextBuilder(consent_verifier=lambda: capture.is_opted_in)
        llm_adapter = LLMClientAdapter(consent_verifier=lambda: capture.is_opted_in)

        # 1. Opt-in phase: pipeline processes screen frame cleanly
        capture.opt_in()
        self.assertTrue(capture.is_opted_in)
        frame = capture.capture_frame(
            active_app="Editor",
            window_title="main.py",
            visible_text="def compute(): return 42",
            captured_at=self.now,
        )
        screen_item = ContextItem(
            item_id="ctx-screen-integrated",
            context_type=ContextType.SCREEN,
            source="screen",
            content=frame.visible_text or "",
            timestamp=self.now,
            metadata={"source_id": frame.frame_id, "source_type": "screen"},
        )
        bounded, _ = builder.build_context_with_report(user_query="compute", context_items=[screen_item])
        self.assertEqual(len(bounded), 1)

        req = ReasoningRequest(
            request_id="req-integrated-ok",
            session_id="sess-integrated-ok",
            user_query="What does compute return?",
            context_items=bounded,
            prompt_version="v1.0.0",
            created_at=self.now,
        )
        res = llm_adapter.generate(req)
        self.assertIsNotNone(res)

        # 2. Revocation phase: consent is withdrawn
        capture.withdraw_consent()
        self.assertFalse(capture.is_opted_in)
        self.assertEqual(len(capture.pending_frames), 0)

        # Bounded builder drops screen item
        bounded_revoked, report_revoked = builder.build_context_with_report(
            user_query="compute",
            context_items=[screen_item],
        )
        self.assertEqual(len(bounded_revoked), 0)
        self.assertEqual(report_revoked[0]["reason"], "consent_revoked")

        # LLM adapter raises CapturePermissionError on screen item
        req_revoked = ReasoningRequest(
            request_id="req-integrated-blocked",
            session_id="sess-integrated-blocked",
            user_query="compute",
            context_items=[screen_item],
            prompt_version="v1.0.0",
            created_at=self.now,
        )
        with self.assertRaises(CapturePermissionError):
            llm_adapter.generate(req_revoked)


if __name__ == "__main__":
    unittest.main()
