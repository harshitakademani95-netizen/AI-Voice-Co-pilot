"""
Exactly Two Harmless Mock Tools for the Agentic Workflow Engine (W4).

Per project requirements:
1. Tool 1: Mock Task Checker (`mock_task_checker`)
   - Accepts sample task data.
   - Returns a simulated task status.
   - Non-consequential (safe, informational).
   - Performs no real external operations.

2. Tool 2: Mock Report Generator (`mock_report_generator`)
   - Accepts sample data or task-checker output.
   - Generates a simulated report in mock memory.
   - Consequential action (`is_consequential=True`, `risk_level=RiskLevel.SENSITIVE`).
   - Requires explicit human approval before execution.

Strict Boundaries:
- Runs strictly in mock mode using in-memory objects.
- Exactly two registered mock tools exist.
- No real APIs, no external network transmission, and no unrestricted computer control.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional
import hashlib

from agentic_workflow.schemas import RiskLevel, ToolSpec


class ToolExecutionError(Exception):
    """Raised when a mock tool fails validation or execution."""
    pass


class InvalidArgumentsError(ToolExecutionError, ValueError):
    """Raised when tool arguments fail validation against the tool specification."""
    pass


# Local in-memory sample database and storage for mock execution
_MOCK_TASK_DATABASE: Dict[str, Dict[str, Any]] = {
    "task-audit-101": {
        "task_id": "task-audit-101",
        "name": "Quarterly Codebase Audit",
        "status": "completed",
        "items_analyzed": 142,
        "anomalies": 0,
    },
    "task-sync-202": {
        "task_id": "task-sync-202",
        "name": "Dependency Vulnerability Scan",
        "status": "completed",
        "items_analyzed": 58,
        "anomalies": 1,
    },
}

_MOCK_GENERATED_REPORTS: Dict[str, Dict[str, Any]] = {}


def mock_task_checker(inputs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Tool 1: Mock Task Checker
    Accepts sample task data and returns a simulated status.
    Informational and non-consequential.
    """
    task_id = inputs.get("task_id")
    if not task_id or not isinstance(task_id, str):
        raise ToolExecutionError("Parameter 'task_id' is required and must be a non-empty string.")

    # Retrieve from local mock database or return default simulated status
    if task_id in _MOCK_TASK_DATABASE:
        data = _MOCK_TASK_DATABASE[task_id]
        return {
            "status": "success",
            "task_id": task_id,
            "task_status": data["status"],
            "details": data,
            "simulated": True,
        }

    # For unknown task_id in mock mode, return standard simulated task status
    return {
        "status": "success",
        "task_id": task_id,
        "task_status": "in_progress",
        "details": {"items_analyzed": 10, "anomalies": 0},
        "simulated": True,
    }


def mock_report_generator(inputs: Dict[str, Any]) -> Dict[str, Any]:
    """
    Tool 2: Mock Report Generator
    Accepts sample data or task-checker output and generates a simulated report.
    Consequential action requiring explicit approval before execution.
    """
    title = inputs.get("title") or inputs.get("report_title")
    sample_data = inputs.get("sample_data") or inputs.get("details")

    if not title or not isinstance(title, str) or not title.strip():
        raise ToolExecutionError("Parameter 'title' (or 'report_title') is required and must be a non-empty string.")

    report_id = f"rep-{hashlib.sha256(title.encode('utf-8')).hexdigest()[:8]}"
    report_entry = {
        "report_id": report_id,
        "title": title,
        "data_summary": sample_data or "Standard simulated report body",
        "generated_by": "mock_report_generator",
        "simulated": True,
    }
    _MOCK_GENERATED_REPORTS[report_id] = report_entry

    return {
        "status": "success",
        "report_id": report_id,
        "title": title,
        "summary": f"Simulated report '{title}' generated successfully.",
        "simulated": True,
    }


# Formal Tool Specifications
TASK_CHECKER_SPEC = ToolSpec(
    name="mock_task_checker",
    description="Accepts sample task data and returns a simulated task status (harmless, informational).",
    input_requirements={
        "task_id": {"type": "string", "description": "Identifier of the task to inspect"}
    },
    is_consequential=False,
    risk_level=RiskLevel.INFORMATIONAL,
    idempotent=True,
    timeout_seconds=5.0,
    max_retries=3,
    required_scopes=["task:read"],
)

REPORT_GENERATOR_SPEC = ToolSpec(
    name="mock_report_generator",
    description="Accepts sample data or task-checker output and generates a simulated report (consequential).",
    input_requirements={
        "title": {"type": "string", "description": "Title of the report to generate"},
        "sample_data": {
            "type": "object",
            "description": "Optional payload or task checker metrics to summarize",
            "optional": True,
        }
    },
    is_consequential=True,
    risk_level=RiskLevel.SENSITIVE,
    idempotent=False,
    timeout_seconds=5.0,
    max_retries=0,
    required_scopes=["report:write"],
)


class ToolRegistry:
    """
    Registry strictly containing ONLY the two permitted harmless mock tools.
    Rejects any unapproved or foreign tool invocations.
    """

    def __init__(self):
        self._tools: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._specs: Dict[str, ToolSpec] = {}

        # Register exclusively the two harmless mock tools
        self._register(TASK_CHECKER_SPEC, mock_task_checker)
        self._register(REPORT_GENERATOR_SPEC, mock_report_generator)

    def _register(self, spec: ToolSpec, func: Callable[[Dict[str, Any]], Any]) -> None:
        self._specs[spec.name] = spec
        self._tools[spec.name] = func

    def get_spec(self, name: str) -> Optional[ToolSpec]:
        """Retrieve specification for a tool."""
        return self._specs.get(name)

    def is_registered(self, name: str) -> bool:
        """Check if tool name is registered."""
        return name in self._tools

    def is_consequential(self, name: str) -> bool:
        """Check if tool is classified as consequential."""
        spec = self.get_spec(name)
        if spec is None:
            raise ToolExecutionError(f"Tool '{name}' is not registered.")
        return spec.is_consequential

    def validate_arguments(self, name: str, inputs: Dict[str, Any]) -> None:
        """
        Validate inputs against tool's declared input requirements.
        Rejects missing required arguments, invalid types, and unexpected arguments.

        Raises:
            ToolExecutionError: If tool is not registered.
            InvalidArgumentsError: If arguments fail schema/type validation or contain unexpected keys.
        """
        if not self.is_registered(name):
            raise ToolExecutionError(
                f"Security violation: Tool '{name}' is not in the permitted harmless mock tools registry."
            )
        if not isinstance(inputs, dict):
            raise InvalidArgumentsError(f"Tool '{name}' inputs must be a dictionary.")

        spec = self.get_spec(name)
        if not spec:
            return

        allowed_keys = set(spec.input_requirements.keys())
        alias_map: Dict[str, str] = {}
        if name == "mock_report_generator":
            alias_map = {"report_title": "title", "details": "sample_data"}

        unexpected_keys = [
            key for key in inputs.keys()
            if key not in allowed_keys and key not in alias_map
        ]
        if unexpected_keys:
            raise InvalidArgumentsError(
                f"Tool '{name}' received unexpected argument(s): {sorted(unexpected_keys)}. "
                f"Allowed arguments: {sorted(allowed_keys)}."
            )

        for param, config in spec.input_requirements.items():
            is_optional = config.get("optional", False) if isinstance(config, dict) else False
            val = inputs.get(param)
            # Support known aliases
            if val is None:
                if name == "mock_report_generator" and param == "title":
                    val = inputs.get("report_title")
                elif name == "mock_report_generator" and param == "sample_data":
                    val = inputs.get("details")

            if not is_optional and val is None:
                raise InvalidArgumentsError(
                    f"Tool '{name}' missing required argument '{param}'."
                )

            if val is not None:
                expected_type = config.get("type") if isinstance(config, dict) else None
                if expected_type == "string":
                    if not isinstance(val, str) or not val.strip():
                        raise InvalidArgumentsError(
                            f"Tool '{name}' argument '{param}' must be a non-empty string."
                        )
                elif expected_type == "object":
                    if not isinstance(val, (dict, list)):
                        raise InvalidArgumentsError(
                            f"Tool '{name}' argument '{param}' must be an object."
                        )

    def execute(self, name: str, inputs: Dict[str, Any]) -> Any:
        """
        Execute tool strictly within mock mode after validating arguments.

        Raises:
            ToolExecutionError: If tool is unknown or arguments are invalid.
        """
        self.validate_arguments(name, inputs)
        func = self._tools[name]
        return func(inputs)

    @property
    def available_tools(self) -> Dict[str, ToolSpec]:
        """Return read-only dictionary of registered tools."""
        return dict(self._specs)


def reset_mock_tools_state() -> None:
    """Reset simulated storage for test isolation."""
    global _MOCK_GENERATED_REPORTS
    _MOCK_GENERATED_REPORTS.clear()
