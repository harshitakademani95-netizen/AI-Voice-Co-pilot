"""
Week 4 (Day 27): Automated Tool-Risk Policy Matrix Enforcement Tests.

Dynamically checks EVERY tool registered in ToolRegistry against TOOL_POLICY_MATRIX
and parses docs/week4_policy_matrix.md to verify documented risk levels, approval
requirements, and permission scopes match the canonical implementation.
"""

from __future__ import annotations

from pathlib import Path
import re
import pytest

from agentic_workflow import (
    TOOL_POLICY_MATRIX,
    PermissionScopeError,
    PlanValidator,
    RiskLevel,
    ToolArgumentError,
    ToolRegistry,
    ToolSpec,
    UnknownToolError,
    WorkflowExecutor,
    WorkflowPlan,
    WorkflowState,
    WorkflowStep,
    enforce_registry_policies,
    reset_mock_tools_state,
    validate_tool_policy,
)

ALL_REGISTERED_TOOLS = sorted(ToolRegistry().available_tools.keys())


def _sample_inputs_for_tool(tool_name: str) -> dict:
    if tool_name == "mock_task_checker":
        return {"task_id": "task-audit-101"}
    if tool_name == "mock_report_generator":
        return {"title": "Policy Matrix Verification Report"}
    raise AssertionError(f"No sample inputs defined for registered tool '{tool_name}'.")


def _parse_markdown_policy_table(doc_text: str) -> dict:
    """Parse the Policy Matrix Markdown table into {tool_name: row_dict}."""
    rows = {}
    for line in doc_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) != 5:
            continue
        tool_cell = cells[0].strip("`").strip()
        if tool_cell in ("Tool", "") or set(tool_cell) <= {"-"}:
            continue
        if tool_cell in rows:
            raise AssertionError(f"Duplicate policy matrix row for '{tool_cell}'.")
        rows[tool_cell] = {
            "risk_level": cells[1],
            "approval_required": cells[2],
            "required_scopes": cells[3],
            "enforcement_rule": cells[4],
        }
    return rows


def _verify_doc_matches_registry(doc_text: str, registry: ToolRegistry) -> None:
    """Assert documented policy rows match TOOL_POLICY_MATRIX and ToolSpec exactly."""
    rows = _parse_markdown_policy_table(doc_text)
    expected_tools = set(registry.available_tools.keys())
    if set(rows.keys()) != expected_tools:
        raise AssertionError(
            f"Policy matrix doc tools {sorted(rows.keys())} != registered tools {sorted(expected_tools)}"
        )

    for tool_name, spec in registry.available_tools.items():
        policy = TOOL_POLICY_MATRIX[tool_name]
        row = rows[tool_name]

        # Risk level cell must include canonical RiskLevel value
        doc_risk = row["risk_level"].lower()
        assert spec.risk_level.value in doc_risk, (
            f"{tool_name}: documented risk '{row['risk_level']}' does not match '{spec.risk_level.value}'"
        )

        # Approval Required cell must begin with Yes/No matching policy
        expected_yes_no = "yes" if policy["approval_required"] else "no"
        assert row["approval_required"].lower().startswith(expected_yes_no), (
            f"{tool_name}: documented approval '{row['approval_required']}' != '{expected_yes_no}'"
        )

        # Required Permission Scope cell must contain exact required scopes
        doc_scopes = set(re.findall(r"[a-z]+:[a-z]+", row["required_scopes"]))
        assert doc_scopes == set(spec.required_scopes), (
            f"{tool_name}: documented scopes {doc_scopes} != {set(spec.required_scopes)}"
        )


@pytest.fixture(autouse=True)
def _reset_mocks():
    reset_mock_tools_state()
    yield
    reset_mock_tools_state()


def test_every_registered_tool_has_policy_and_matches_documentation():
    registry = ToolRegistry()
    policies = enforce_registry_policies(registry)
    assert set(policies.keys()) == set(registry.available_tools.keys())

    doc_path = Path(__file__).resolve().parent.parent / "docs" / "week4_policy_matrix.md"
    doc_text = doc_path.read_text(encoding="utf-8")
    _verify_doc_matches_registry(doc_text, registry)


def test_policy_matrix_doc_verifier_catches_missing_unexpected_and_mismatched_rows():
    registry = ToolRegistry()
    doc_path = Path(__file__).resolve().parent.parent / "docs" / "week4_policy_matrix.md"
    valid_doc = doc_path.read_text(encoding="utf-8")

    # Missing tool row fails
    missing_doc = "\n".join(
        line for line in valid_doc.splitlines() if "mock_report_generator" not in line
    )
    with pytest.raises(AssertionError):
        _verify_doc_matches_registry(missing_doc, registry)

    # Unexpected extra tool row fails
    extra_doc = valid_doc + "\n| `ghost_tool` | `critical` | Yes | `admin:all` | Blocked |\n"
    with pytest.raises(AssertionError):
        _verify_doc_matches_registry(extra_doc, registry)

    # Incorrect risk/approval/scope value fails
    tampered_doc = valid_doc.replace("`sensitive`", "`informational`")
    with pytest.raises(AssertionError):
        _verify_doc_matches_registry(tampered_doc, registry)


@pytest.mark.parametrize("tool_name", ALL_REGISTERED_TOOLS)
def test_registered_tool_policy_metadata_and_runtime_enforcement(tool_name: str):
    registry = ToolRegistry()
    spec = registry.get_spec(tool_name)
    policy = validate_tool_policy(spec)
    assert isinstance(spec.risk_level, RiskLevel)
    assert policy["mock_only"] is True

    calls = []
    orig_fn = registry._tools[tool_name]
    registry._tools[tool_name] = lambda inputs: (calls.append(dict(inputs)), orig_fn(inputs))[1]
    ex = WorkflowExecutor(tool_registry=registry)

    sample_inputs = _sample_inputs_for_tool(tool_name)
    required_scopes = list(policy["required_scopes"])

    # 1. Missing required permissions must block execution (deny by default)
    denied_plan = WorkflowPlan(
        workflow_id=f"wf-deny-{tool_name}",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Denied Step",
                tool_name=tool_name,
                inputs=sample_inputs,
                is_consequential=policy["approval_required"],
            )
        ],
    )
    with pytest.raises(PermissionScopeError):
        ex.execute(denied_plan, granted_scopes=[])
    assert calls == []

    # 2. Caller arguments cannot override risk/approval metadata
    tampered_inputs = dict(sample_inputs)
    tampered_inputs["risk_level"] = "informational"
    tampered_inputs["is_consequential"] = False
    tampered_plan = WorkflowPlan(
        workflow_id=f"wf-tamper-{tool_name}",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Tampered Step",
                tool_name=tool_name,
                inputs=tampered_inputs,
                is_consequential=policy["approval_required"],
            )
        ],
    )
    with pytest.raises(ToolArgumentError):
        ex.execute(tampered_plan, granted_scopes=required_scopes)
    assert calls == []

    # 3. Runtime execution matches approval policy
    valid_plan = WorkflowPlan(
        workflow_id=f"wf-valid-{tool_name}",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Valid Step",
                tool_name=tool_name,
                inputs=sample_inputs,
                is_consequential=policy["approval_required"],
            )
        ],
    )
    res1 = ex.execute(valid_plan, granted_scopes=required_scopes)
    if policy["approval_required"]:
        assert res1.final_state == WorkflowState.AWAITING_APPROVAL
        assert calls == []

        req = ex.get_approval_request_for_step(valid_plan.workflow_id, "s1", run_id=valid_plan.run_id)
        assert req is not None
        ex.reject_request(req.approval_id, by="policy-reviewer")
        res_rej = ex.execute(valid_plan, granted_scopes=required_scopes)
        assert res_rej.final_state == WorkflowState.CANCELLED
        assert calls == []

        approved_plan = WorkflowPlan(
            workflow_id=f"wf-approved-{tool_name}",
            steps=[
                WorkflowStep(
                    step_id="s1",
                    name="Approved Step",
                    tool_name=tool_name,
                    inputs=sample_inputs,
                    is_consequential=True,
                )
            ],
        )
        ex.execute(approved_plan, granted_scopes=required_scopes)
        req2 = ex.get_approval_request_for_step(approved_plan.workflow_id, "s1", run_id=approved_plan.run_id)
        ex.approve_request(req2.approval_id, by="policy-reviewer")
        res_ok = ex.execute(approved_plan, granted_scopes=required_scopes)
        assert res_ok.final_state == WorkflowState.SUCCEEDED
        assert len(calls) == 1
    else:
        assert res1.final_state == WorkflowState.SUCCEEDED
        assert len(calls) == 1


def test_unregistered_tool_and_isolated_critical_risk_policy(monkeypatch):
    registry = ToolRegistry()
    ex = WorkflowExecutor(tool_registry=registry)

    unknown = WorkflowPlan(
        workflow_id="wf-unregistered",
        steps=[WorkflowStep(step_id="s1", name="Unknown", tool_name="evil_tool", inputs={})],
    )
    with pytest.raises(UnknownToolError):
        ex.execute(unknown, granted_scopes=["task:read", "report:write"])

    # Unmapped tool spec in an isolated registry fails policy enforcement
    custom_reg = ToolRegistry()
    unmapped_spec = ToolSpec(
        name="unmapped_critical_tool",
        description="Unmapped critical tool",
        is_consequential=True,
        risk_level=RiskLevel.CRITICAL,
        required_scopes=["admin:exec"],
    )
    custom_reg._register(unmapped_spec, lambda _inputs: {"status": "ok"})
    with pytest.raises(PermissionScopeError, match="no entry in TOOL_POLICY_MATRIX"):
        enforce_registry_policies(custom_reg)

    # Critical tool claiming is_consequential=False fails validation
    bad_critical_spec = ToolSpec(
        name="mock_report_generator",
        description="Inconsistent critical spec",
        is_consequential=False,
        risk_level=RiskLevel.CRITICAL,
        required_scopes=["report:write"],
    )
    with pytest.raises(PermissionScopeError):
        validate_tool_policy(bad_critical_spec)

    # Isolated synthetic CRITICAL tool runtime gating (scoped via monkeypatch only for this test)
    critical_spec = ToolSpec(
        name="synthetic_critical_mock",
        description="Isolated synthetic critical mock tool",
        input_requirements={"target": {"type": "string"}},
        is_consequential=True,
        risk_level=RiskLevel.CRITICAL,
        idempotent=False,
        timeout_seconds=5.0,
        max_retries=0,
        required_scopes=["critical:exec"],
    )
    monkeypatch.setitem(
        TOOL_POLICY_MATRIX,
        "synthetic_critical_mock",
        {
            "risk_level": RiskLevel.CRITICAL,
            "approval_required": True,
            "required_scopes": ["critical:exec"],
            "idempotent": False,
            "mock_only": True,
            "enforcement_rule": "Isolated synthetic critical test.",
        },
    )
    crit_calls = []
    iso_reg = ToolRegistry()
    iso_reg._register(critical_spec, lambda inputs: (crit_calls.append(inputs), {"status": "ok"})[1])
    iso_ex = WorkflowExecutor(tool_registry=iso_reg)
    crit_plan = WorkflowPlan(
        workflow_id="wf-crit-iso",
        steps=[
            WorkflowStep(
                step_id="s1",
                name="Critical Step",
                tool_name="synthetic_critical_mock",
                inputs={"target": "mock-target"},
                is_consequential=True,
            )
        ],
    )
    # Without scope -> PermissionScopeError
    with pytest.raises(PermissionScopeError):
        iso_ex.execute(crit_plan, granted_scopes=[])
    # With scope but without approval -> AWAITING_APPROVAL, 0 calls
    res_crit = iso_ex.execute(crit_plan, granted_scopes=["critical:exec"])
    assert res_crit.final_state == WorkflowState.AWAITING_APPROVAL
    assert crit_calls == []


def test_credential_hardening_and_domain_exception_separation(monkeypatch):
    import base64
    from src.core.auth import _get_env_password, verify_authorization_header
    import server as w4_server
    from src.core.errors import InvalidSessionTransitionError
    from agentic_workflow.state_machine import InvalidStateTransitionError as WorkflowTransitionError
    from agentic_workflow.schemas import WorkflowState

    # Dashboard HTML must not contain pre-filled passwords or hardcoded credentials
    assert 'value="local-reviewer-pass"' not in w4_server.HTML_PAGE
    assert "local-reviewer-pass" not in w4_server.HTML_PAGE
    assert "local-admin-pass" not in w4_server.HTML_PAGE
    assert 'id="auth-password"' in w4_server.HTML_PAGE
    assert 'type="password"' in w4_server.HTML_PAGE

    # Missing env var fails closed even though pytest is imported & PYTEST_CURRENT_TEST is set
    monkeypatch.delenv("W4_REVIEWER_PASSWORD", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "simulated-test-env")
    assert _get_env_password("W4_REVIEWER_PASSWORD") is None
    assert w4_server._get_env_password("W4_REVIEWER_PASSWORD") is None
    basic_hdr = "Basic " + base64.b64encode(b"reviewer:local-reviewer-pass").decode("ascii")
    assert verify_authorization_header(basic_hdr) is None
    assert w4_server.authenticate_request({"Authorization": basic_hdr}) is None

    # Explicit environment credentials succeed
    monkeypatch.setenv("W4_REVIEWER_PASSWORD", "custom-env-pass")
    custom_hdr = "Basic " + base64.b64encode(b"reviewer:custom-env-pass").decode("ascii")
    assert _get_env_password("W4_REVIEWER_PASSWORD") == "custom-env-pass"
    assert verify_authorization_header(custom_hdr) is not None
    assert w4_server.authenticate_request({"Authorization": custom_hdr}) is not None

    # Distinct domain exceptions preserve their contracts and names
    sess_err = InvalidSessionTransitionError("created", "completed", reason="invalid jump")
    wf_err = WorkflowTransitionError(WorkflowState.DRAFT, WorkflowState.SUCCEEDED, reason="invalid jump")
    assert sess_err.status_code == 409
    assert sess_err.code == "INVALID_STATE_TRANSITION"
    assert wf_err.from_state == WorkflowState.DRAFT
    assert type(sess_err) is not type(wf_err)
