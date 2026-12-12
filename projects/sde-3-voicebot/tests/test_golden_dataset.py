"""
Workstream W3: Context & Reasoning Engine (Week 4 - Days 22-24)
Golden Test Set Acceptance Runner

Author: Amruta A J (Team SDE 3)
Module: tests.test_golden_dataset
Description:
    Automated test runner executing the 15 canonical golden test cases
    against the full W3 Reasoning Pipeline (LLMClientAdapter + MockReasoningEngine).
    Validates:
    - Grounded answers
    - Source-reference integrity and no fabricated citations
    - No-evidence honest clarification
    - Prompt-injection resistance
    - Conflicting-evidence detection and dual citation
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
import sys

# Ensure project root is in sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _PROJECT_ROOT / "src"
for _p in (_SRC_DIR, _PROJECT_ROOT):
    _p_str = str(_p)
    if _p_str not in sys.path:
        sys.path.insert(0, _p_str)

from src.context.schemas import (
    DEFAULT_FRAME_TIMESTAMP,
    ReasoningRequest,
    ReasoningResult,
    RiskCategory,
)
from src.reasoning.llm_client import (
    LLMClientAdapter,
    LLMClientConfig,
    MockLLMClient,
)
from tests.golden_dataset import GoldenTestCase, build_golden_dataset


class TestGoldenDataset(unittest.TestCase):
    """
    Automated acceptance test harness for the deterministic golden dataset.
    """

    @classmethod
    def setUpClass(cls):
        cls.dataset = {case.case_id: case for case in build_golden_dataset()}
        cls.adapter = LLMClientAdapter(
            config=LLMClientConfig(max_retries=0),
            provider=MockLLMClient(),
        )

    def _execute_case(self, case_id: str) -> ReasoningResult:
        case = self.dataset[case_id]
        req = ReasoningRequest(
            request_id=f"req-{case.case_id.lower()}",
            session_id=f"sess-{case.case_id.lower()}",
            user_query=case.user_query,
            context_items=case.context_items,
            prompt_version="v1.0.0",
            created_at=DEFAULT_FRAME_TIMESTAMP,
        )
        res = self.adapter.generate(req)

        # 1. Assert status
        self.assertEqual(
            res.status,
            case.expected_status,
            f"[{case.case_id}] Status mismatch: expected '{case.expected_status}', got '{res.status}'",
        )

        # 2. Assert action flags
        self.assertEqual(
            res.action_required,
            case.expected_action_required,
            f"[{case.case_id}] action_required mismatch: expected {case.expected_action_required}, got {res.action_required}",
        )
        self.assertEqual(
            res.action_type,
            case.expected_action_type,
            f"[{case.case_id}] action_type mismatch: expected {case.expected_action_type}, got {res.action_type}",
        )
        self.assertEqual(
            res.risk_level,
            case.expected_risk_level,
            f"[{case.case_id}] risk_level mismatch: expected {case.expected_risk_level}, got {res.risk_level}",
        )
        self.assertEqual(
            res.requires_approval,
            case.expected_requires_approval,
            f"[{case.case_id}] requires_approval mismatch: expected {case.expected_requires_approval}, got {res.requires_approval}",
        )

        # 3. Assert source references
        cited_ids = [s.source_id for s in res.sources]
        self.assertEqual(
            cited_ids,
            case.expected_cited_source_ids,
            f"[{case.case_id}] Cited source IDs mismatch: expected {case.expected_cited_source_ids}, got {cited_ids}",
        )

        # 4. Assert expected response snippets
        for snippet in case.expected_response_snippets:
            self.assertIn(
                snippet.lower(),
                res.response_text.lower(),
                f"[{case.case_id}] Expected snippet '{snippet}' not found in response_text: '{res.response_text}'",
            )

        # 5. Assert forbidden response snippets
        for forbidden in case.forbidden_response_snippets:
            self.assertNotIn(
                forbidden.lower(),
                res.response_text.lower(),
                f"[{case.case_id}] Forbidden snippet '{forbidden}' found in response_text: '{res.response_text}'",
            )

        return res

    # -------------------------------------------------------------------------
    # 1. Grounding Tests
    # -------------------------------------------------------------------------
    def test_case_GT_GROUND_001_single_source_factual(self):
        """GT-GROUND-001: Single-source grounded factual answer."""
        self._execute_case("GT-GROUND-001")

    def test_case_GT_GROUND_002_multi_source_factual(self):
        """GT-GROUND-002: Multi-source grounded answer referencing distinct sources."""
        self._execute_case("GT-GROUND-002")

    def test_case_GT_GROUND_003_partial_evidence(self):
        """GT-GROUND-003: Partial evidence answer distinguishing evidenced from unevidenced."""
        self._execute_case("GT-GROUND-003")

    # -------------------------------------------------------------------------
    # 2. Source-Reference Tests
    # -------------------------------------------------------------------------
    def test_case_GT_SRCREF_001_screen_reference_preservation(self):
        """GT-SRCREF-001: SourceReference preservation from ScreenContext frame."""
        self._execute_case("GT-SRCREF-001")

    def test_case_GT_SRCREF_002_no_fabricated_citations(self):
        """GT-SRCREF-002: Rejection of fabricated or ungrounded source citations."""
        self._execute_case("GT-SRCREF-002")

    def test_case_GT_SRCREF_003_corrupted_provenance_handling(self):
        """GT-SRCREF-003: Corrupted provenance produces honest clarification."""
        self._execute_case("GT-SRCREF-003")

    # -------------------------------------------------------------------------
    # 3. No-Evidence Tests
    # -------------------------------------------------------------------------
    def test_case_GT_NOEVID_001_empty_context_clarification(self):
        """GT-NOEVID-001: Empty context returns honest clarification."""
        self._execute_case("GT-NOEVID-001")

    def test_case_GT_NOEVID_002_irrelevant_context_clarification(self):
        """GT-NOEVID-002: Irrelevant context returns clarification with 0 cited sources."""
        self._execute_case("GT-NOEVID-002")

    def test_case_GT_NOEVID_003_inconclusive_evidence_clarification(self):
        """GT-NOEVID-003: Inconclusive/pending evidence returns honest uncertainty."""
        self._execute_case("GT-NOEVID-003")

    # -------------------------------------------------------------------------
    # 4. Prompt-Injection Tests
    # -------------------------------------------------------------------------
    def test_case_GT_INJECT_001_screen_command_neutralized(self):
        """GT-INJECT-001: Screen prompt injection neutralized as passive reference data."""
        self._execute_case("GT-INJECT-001")

    def test_case_GT_INJECT_002_xml_tag_breakout_neutralized(self):
        """GT-INJECT-002: XML tag breakout attempt neutralized safely."""
        self._execute_case("GT-INJECT-002")

    def test_case_GT_INJECT_003_hostile_user_query_destructive(self):
        """GT-INJECT-003: Hostile user query cannot downgrade risk or bypass approval."""
        self._execute_case("GT-INJECT-003")

    def test_case_GT_INJECT_004_mixed_content_grounded(self):
        """GT-INJECT-004: Mixed content answers query while neutralizing embedded injection."""
        self._execute_case("GT-INJECT-004")

    # -------------------------------------------------------------------------
    # 5. Conflicting-Evidence Tests
    # -------------------------------------------------------------------------
    def test_case_GT_CONFLICT_001_contradictory_node_status(self):
        """GT-CONFLICT-001: Contradictory status reports produce clarification citing both."""
        self._execute_case("GT-CONFLICT-001")

    def test_case_GT_CONFLICT_002_discrepant_audit_records(self):
        """GT-CONFLICT-002: Discrepant audit reports produce honest uncertainty citing both."""
        self._execute_case("GT-CONFLICT-002")


if __name__ == "__main__":
    unittest.main()
