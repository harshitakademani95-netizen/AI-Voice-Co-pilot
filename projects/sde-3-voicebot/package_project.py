"""
Clean distributable ZIP packager for AI Voice Co-Pilot (Week 3).

Excludes generated runtime data (data/proposals/*.json, data/workflow_state.json, etc.),
Python caches, virtual environments, secrets, and Git metadata while preserving all
required source files, tests, configuration files, and documentation.
"""

from __future__ import annotations

from pathlib import Path
import zipfile

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "data",
    "dist",
    "build",
    "recordings",
    "audio_cache",
    "screenshots",
}

EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".pyd", ".log", ".zip", ".pem", ".key", ".token")
EXCLUDED_FILENAMES = {".env", ".env.local", "credentials.json", "Thumbs.db", ".DS_Store"}


def should_exclude(rel_path: Path) -> bool:
    """Return True if a relative path should be excluded from the distributable ZIP."""
    if any(part in EXCLUDED_DIRS for part in rel_path.parts):
        return True
    name = rel_path.name
    if name in EXCLUDED_FILENAMES or name.startswith(".env."):
        return True
    if name.endswith(EXCLUDED_SUFFIXES) or ".tmp." in name:
        return True
    return False


def build_clean_dist_zip(
    root_dir: Path | None = None,
    output_zip: Path | None = None,
) -> Path:
    """Create a clean distributable ZIP excluding runtime state and caches."""
    root = (root_dir or Path(__file__).resolve().parent).resolve()
    target = output_zip or (root / "dist" / "ai-voice-copilot-week3.zip")
    target.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(root)
            if should_exclude(rel):
                continue
            zf.write(file_path, arcname=rel.as_posix())

    return target


if __name__ == "__main__":
    zip_path = build_clean_dist_zip()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
    print(f"Created clean ZIP: {zip_path} ({len(names)} files)")
