"""
Compatibility re-export shim for legacy root-level imports.

Canonical workflow schemas live exclusively in:
    projects/sde-3-voicebot/agentic_workflow/schemas.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_CANONICAL_PATH = (
    Path(__file__).resolve().parent.parent
    / "projects"
    / "sde-3-voicebot"
    / "agentic_workflow"
    / "schemas.py"
)

_resolved_canonical = str(_CANONICAL_PATH.resolve())
_mod = next(
    (
        m
        for m in list(sys.modules.values())
        if getattr(m, "__file__", None)
        and str(Path(m.__file__).resolve()) == _resolved_canonical
    ),
    None,
)

if _mod is None:
    _CANONICAL_MOD_NAME = "_canonical_sde3_agentic_workflow_schemas"
    _mod = sys.modules.get(_CANONICAL_MOD_NAME)
    if _mod is None:
        _spec = importlib.util.spec_from_file_location(_CANONICAL_MOD_NAME, _CANONICAL_PATH)
        if _spec is None or _spec.loader is None:
            raise ImportError(f"Cannot load canonical workflow schemas from {_CANONICAL_PATH}")
        _mod = importlib.util.module_from_spec(_spec)
        sys.modules[_CANONICAL_MOD_NAME] = _mod
        _spec.loader.exec_module(_mod)

for _name in dir(_mod):
    if not _name.startswith("_"):
        globals()[_name] = getattr(_mod, _name)

del _name, _mod, _resolved_canonical
