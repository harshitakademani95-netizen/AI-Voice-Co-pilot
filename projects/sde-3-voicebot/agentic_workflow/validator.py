"""
Plan Validator and Tool Registry Enforcement — Week 2 (Days 8–9)

Provides deep validation of WorkflowPlan beyond schema checks:
- Missing dependency detection
- Cycle detection (DFS)
- Clear per-step error messages
- Allow-listed tool registry enforcement
- Tool argument validation against ToolSpec.input_requirements
- Permission scope enforcement (risk-level gating)
- Rejection of unknown tools

No external actions. Mock mode only.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from agentic_workflow.schemas import (
    InvalidPlanError,
    PermissionScopeError,
    PlanValidationError,
    RiskLevel,
    ToolArgumentError,
    ToolSpec,
    UnknownToolError,
    WorkflowPlan,
    WorkflowStep,
)
from agentic_workflow.tools import ToolExecutionError, ToolRegistry


# ---------------------------------------------------------------------------
# Permission Policy
# ---------------------------------------------------------------------------

# Default allowed risk levels for automatic (non-approval-gated) execution.
# SENSITIVE and CRITICAL levels require explicit approval (approval-gated).
AUTO_EXECUTE_ALLOWED_RISK_LEVELS: Set[RiskLevel] = {
    RiskLevel.INFORMATIONAL,
    RiskLevel.LOW,
}

APPROVAL_REQUIRED_RISK_LEVELS: Set[RiskLevel] = {
    RiskLevel.SENSITIVE,
    RiskLevel.CRITICAL,
}

# Canonical Day 26 Tool-Risk Policy Matrix covering every registered tool.
TOOL_POLICY_MATRIX: Dict[str, Dict[str, Any]] = {
    "mock_task_checker": {
        "risk_level": RiskLevel.INFORMATIONAL,
        "approval_required": False,
        "required_scopes": ["task:read"],
        "idempotent": True,
        "mock_only": True,
        "enforcement_rule": (
            "Auto-executable when 'task:read' scope is granted; deny by default if scope is missing; "
            "idempotent with bounded retries (max_retries=3)."
        ),
    },
    "mock_report_generator": {
        "risk_level": RiskLevel.SENSITIVE,
        "approval_required": True,
        "required_scopes": ["report:write"],
        "idempotent": False,
        "mock_only": True,
        "enforcement_rule": (
            "Approval-gated (requires explicit human approval and 'report:write' scope); "
            "non-idempotent (max_retries=0); blocked if pending, rejected, or expired."
        ),
    },
}


def validate_tool_policy(spec: Optional[ToolSpec]) -> Dict[str, Any]:
    """
    Validate that a registered ToolSpec has a complete, consistent entry in
    TOOL_POLICY_MATRIX and conforms to risk-level invariants.
    """
    if spec is None:
        raise PermissionScopeError("Policy violation: missing ToolSpec for tool.")
    if spec.name not in TOOL_POLICY_MATRIX:
        raise PermissionScopeError(
            f"Policy violation: registered tool '{spec.name}' has no entry in TOOL_POLICY_MATRIX."
        )
    policy = TOOL_POLICY_MATRIX[spec.name]
    if not isinstance(spec.risk_level, RiskLevel) or spec.risk_level != policy["risk_level"]:
        raise PermissionScopeError(
            f"Policy violation: tool '{spec.name}' risk_level '{spec.risk_level}' does not match "
            f"policy '{policy['risk_level']}'."
        )
    if spec.risk_level in APPROVAL_REQUIRED_RISK_LEVELS and not spec.is_consequential:
        raise PermissionScopeError(
            f"Policy violation: approval-required tool '{spec.name}' ({spec.risk_level.value}) "
            f"must declare is_consequential=True."
        )
    if bool(spec.is_consequential) != bool(policy["approval_required"]):
        raise PermissionScopeError(
            f"Policy violation: tool '{spec.name}' approval requirement mismatch."
        )
    if list(spec.required_scopes) != list(policy["required_scopes"]):
        raise PermissionScopeError(
            f"Policy violation: tool '{spec.name}' required_scopes {spec.required_scopes} "
            f"do not match policy {policy['required_scopes']}."
        )
    return policy


def enforce_registry_policies(registry: ToolRegistry) -> Dict[str, Dict[str, Any]]:
    """Verify every tool registered in `registry` has a valid matching policy entry."""
    return {
        name: validate_tool_policy(spec)
        for name, spec in registry.available_tools.items()
    }


# ---------------------------------------------------------------------------
# PlanValidator
# ---------------------------------------------------------------------------

class PlanValidator:
    """
    Validates a WorkflowPlan against the tool registry and permission policy.

    Runs the following checks in order:
    1. Non-empty steps
    2. Unique step IDs
    3. All referenced tools are registered
    4. No unknown dependencies
    5. Dependencies appear earlier in the step list (forward-only)
    6. No self-dependencies
    7. No cyclic dependencies (DFS)
    8. Tool argument validation (required keys present in inputs)
    9. Permission scope: risk-level not exceeded without is_consequential flag
    """

    def __init__(self, registry: Optional[ToolRegistry] = None):
        self.registry = registry or ToolRegistry()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def validate(
        self,
        plan: WorkflowPlan,
        granted_scopes: Optional[List[str]] = None,
    ) -> List[str]:
        """
        Run all validation checks on the plan.

        Args:
            plan: WorkflowPlan to validate.
            granted_scopes: Scopes granted to the caller. None or [] denies tools
                that declare required_scopes (deny by default).

        Returns:
            List of error messages (empty = valid).

        Raises:
            PlanValidationError with the first critical error found.
        """
        errors: List[str] = []

        # 1. Non-empty
        if not plan.steps:
            raise PlanValidationError("WorkflowPlan must contain at least one step.")

        step_ids: List[str] = [s.step_id for s in plan.steps]
        step_map: Dict[str, WorkflowStep] = {s.step_id: s for s in plan.steps}
        seen: Set[str] = set()

        # Pass 1: Unique IDs, tool registration, self/missing dependencies
        for idx, step in enumerate(plan.steps):
            if step.step_id in seen:
                raise PlanValidationError(
                    f"Duplicate step_id '{step.step_id}' at index {idx}. Step IDs must be unique."
                )
            seen.add(step.step_id)

            if not self.registry.is_registered(step.tool_name):
                raise UnknownToolError(
                    f"Step '{step.step_id}' references unknown tool '{step.tool_name}'. "
                    f"Permitted tools: {sorted(self.registry.available_tools.keys())}."
                )

            for dep in step.dependencies:
                if dep == step.step_id:
                    raise PlanValidationError(f"Step '{step.step_id}' cannot depend on itself.")
                if dep not in step_map:
                    raise PlanValidationError(
                        f"Step '{step.step_id}' references missing dependency '{dep}'. "
                        f"Dependency must be declared as a step in the plan."
                    )

        # Pass 2: Full cycle detection (DFS) before dependency ordering
        cycle_error = self._detect_cycles(step_ids, step_map)
        if cycle_error:
            raise PlanValidationError(cycle_error)

        # Pass 3: Dependency ordering, arguments, and permission scopes
        ordered_seen: Set[str] = set()
        for step in plan.steps:
            dep_errors = self._check_dependencies(step, ordered_seen, step_map)
            errors.extend(dep_errors)
            if dep_errors:
                raise PlanValidationError(dep_errors[0])
            ordered_seen.add(step.step_id)

            arg_errors = self._validate_arguments(step)
            errors.extend(arg_errors)
            if arg_errors:
                raise ToolArgumentError(arg_errors[0])

            scope_errors = self._check_permission_scope(step, granted_scopes=granted_scopes)
            errors.extend(scope_errors)
            if scope_errors:
                raise PermissionScopeError(scope_errors[0])

        return errors

    # ------------------------------------------------------------------
    # Individual checks
    # ------------------------------------------------------------------

    def _check_dependencies(
        self,
        step: WorkflowStep,
        already_seen: Set[str],
        step_map: Dict[str, WorkflowStep],
    ) -> List[str]:
        errors: List[str] = []
        for dep in step.dependencies:
            if dep == step.step_id:
                errors.append(f"Step '{step.step_id}' cannot depend on itself.")
            elif dep not in step_map:
                errors.append(
                    f"Step '{step.step_id}' references missing dependency '{dep}'. "
                    f"Dependency must be declared as a step in the plan."
                )
            elif dep not in already_seen:
                errors.append(
                    f"Step '{step.step_id}' depends on '{dep}', but '{dep}' "
                    f"must appear earlier in the step list."
                )
        return errors

    def _validate_arguments(self, step: WorkflowStep) -> List[str]:
        """
        Validate step inputs against the tool's declared input_requirements
        via ToolRegistry.validate_arguments (rejecting missing, invalid-type,
        and unexpected arguments).
        """
        errors: List[str] = []
        if not self.registry.is_registered(step.tool_name):
            return errors  # unknown tool handled elsewhere

        try:
            self.registry.validate_arguments(step.tool_name, step.inputs)
        except ToolExecutionError as exc:
            errors.append(
                f"Step '{step.step_id}' (tool '{step.tool_name}') argument validation failed: {exc}"
            )
        return errors

    def _check_permission_scope(
        self,
        step: WorkflowStep,
        granted_scopes: Optional[List[str]] = None,
    ) -> List[str]:
        """
        Verify risk-level and required_scopes permission policy (deny by default).

        - A step with SENSITIVE or CRITICAL risk must have is_consequential=True.
        - Every scope in spec.required_scopes must be present in granted_scopes;
          if granted_scopes is None or empty, required scopes are denied by default.
        """
        errors: List[str] = []
        spec = self.registry.get_spec(step.tool_name)
        if not spec:
            return errors

        validate_tool_policy(spec)

        if spec.risk_level in APPROVAL_REQUIRED_RISK_LEVELS and not step.is_consequential:
            errors.append(
                f"Step '{step.step_id}' uses tool '{step.tool_name}' which has risk level "
                f"'{spec.risk_level.value}' (approval-required), but step.is_consequential is False. "
                f"Set is_consequential=True to acknowledge the approval requirement."
            )

        effective_scopes = set(granted_scopes) if granted_scopes is not None else set()
        for scope in spec.required_scopes:
            if scope not in effective_scopes:
                errors.append(
                    f"Permission scope error: Step '{step.step_id}' (tool '{step.tool_name}') "
                    f"requires scope '{scope}', which is not in granted scopes: {sorted(effective_scopes)}."
                )
        return errors

    def _detect_cycles(
        self, step_ids: List[str], step_map: Dict[str, WorkflowStep]
    ) -> Optional[str]:
        """
        DFS cycle detection across the full dependency graph.
        Returns error message string on cycle, None if acyclic.
        """
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {sid: WHITE for sid in step_ids}
        path: List[str] = []

        def dfs(sid: str) -> Optional[str]:
            color[sid] = GRAY
            path.append(sid)
            step = step_map.get(sid)
            if step:
                for dep in step.dependencies:
                    if dep not in color:
                        continue
                    if color[dep] == GRAY:
                        cycle_start = path.index(dep)
                        return " -> ".join(path[cycle_start:] + [dep])
                    if color[dep] == WHITE:
                        found = dfs(dep)
                        if found:
                            return found
            path.pop()
            color[sid] = BLACK
            return None

        for sid in step_ids:
            if color[sid] == WHITE:
                cycle_path = dfs(sid)
                if cycle_path:
                    return f"Cyclic dependency detected in workflow steps: {cycle_path}."
        return None


# ---------------------------------------------------------------------------
# Convenience function
# ---------------------------------------------------------------------------

def validate_plan(
    plan: WorkflowPlan,
    registry: Optional[ToolRegistry] = None,
    granted_scopes: Optional[List[str]] = None,
) -> None:
    """
    Validate a WorkflowPlan against the tool registry.

    Raises:
        PlanValidationError (or subclass) on first failure.
    """
    validator = PlanValidator(registry=registry)
    validator.validate(plan, granted_scopes=granted_scopes)
