"""Run artifacts: where they live, who can read them, and how long they stay.

Prompt logs and records carry cluster text, so they live under `~/.evolv/runs/` with a
0700 directory and 0600 files, gitignored, and they are not committed. Only a scanned,
reviewed fixture leaves that directory, and it goes to `tests/fixtures/` deliberately.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RETENTION_DAYS = 14
ARTIFACT_SUFFIXES = (".prompts.jsonl", ".records.json", ".summary.json")


def runs_dir(home: Path | None = None) -> Path:
    """The artifact directory, created 0700 on first use."""
    base = Path(home) if home else Path(os.environ.get("EVOLV_HOME", Path.home() / ".evolv"))
    if base.name != ".evolv":
        base = base / ".evolv"
    path = base / "runs"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def write_private(path: Path, data: object) -> Path:
    """Write JSON readable only by the owner."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(data, indent=2, default=str) + "\n")
    path.chmod(0o600)
    return path


def provider_model(response: object, configured: str = "") -> str:
    """The model string the provider returned, not the alias we asked for."""
    meta = getattr(response, "response_metadata", None) or {}
    for key in ("model_name", "model", "model_id"):
        value = meta.get(key) if isinstance(meta, dict) else None
        if value:
            return str(value)
    return configured or "unknown"


def tighten(directory: Path | None = None) -> list[Path]:
    """Make every existing artifact owner-only, and say which were changed.

    Earlier releases wrote prompt logs through a plain `open()`, so they inherited the
    umask and landed 0644 while the records beside them were 0600. The directory was
    0700, which limited the exposure, but the fix has to reach the files already on disk.
    """
    base = directory or runs_dir()
    changed: list[Path] = []
    base.chmod(0o700)
    for path in sorted(base.iterdir()):
        if not path.is_file() or not path.name.endswith(ARTIFACT_SUFFIXES):
            continue
        if path.stat().st_mode & 0o077:
            path.chmod(0o600)
            changed.append(path)
    return changed
