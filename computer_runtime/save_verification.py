"""Small, filesystem-only helpers for verifying a saved document."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Optional


def _workspace_file(path: str | Path, workspace: str | Path) -> Path:
    root = Path(workspace).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"Path is outside workspace: {candidate}") from exc
    return candidate


def capture_file_version(path: str | Path, workspace: str | Path) -> Optional[Dict[str, Any]]:
    """Return a stable-enough metadata/hash snapshot, or None if absent."""
    candidate = _workspace_file(path, workspace)
    if not candidate.exists():
        return None
    if not candidate.is_file():
        return None

    stat = candidate.stat()
    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return {"mtime_ns": stat.st_mtime_ns, "size": stat.st_size, "sha256": digest}


def verify_saved_file(
    path: str | Path,
    workspace: str | Path,
    expected_text: str,
    before_version: Optional[Dict[str, Any]],
    edited_window_id: Optional[str],
    current_window_id: Optional[str],
) -> bool:
    """Verify exact UTF-8 text, same target window, and a changed file version."""
    if not isinstance(expected_text, str):
        raise TypeError("expected_text must be str")
    if not edited_window_id or not current_window_id or edited_window_id != current_window_id:
        return False

    candidate = _workspace_file(path, workspace)
    try:
        disk_text = candidate.read_text(encoding="utf-8-sig")
        after_version = capture_file_version(candidate, workspace)
    except (OSError, UnicodeError):
        return False
    if after_version is None:
        return False

    normalize = lambda text: text.replace("\r\n", "\n")
    if normalize(disk_text) != normalize(expected_text):
        return False
    return before_version is None or after_version != before_version
