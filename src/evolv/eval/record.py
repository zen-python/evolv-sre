"""Capture a real run as a replay fixture: redacted, and refused if a canary leaks.

Spec v3.1 section 15 (determinism aids). A recording is only useful if it can be
committed, so every prompt and reply passes through redaction, and the fixture is
checked against the run's canary values before it is written. A leak is an error, not
a warning: a fixture with a secret in it would be a permanent one.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evolv.security.redact import redact_text


class CanaryLeak(RuntimeError):
    pass


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    return value


def fixture(exchanges: list[dict], *, scenario: str, canaries: list[str]) -> dict:
    """A replay fixture from recorded exchanges, or CanaryLeak if one escaped."""
    out = {
        "scenario": scenario,
        "attempt": 1,
        "exchanges": [
            {**e, "prompt": _redact(e.get("prompt", "")), "reply": _redact(e.get("reply"))}
            for e in exchanges
        ],
    }
    text = json.dumps(out)
    leaked = [c for c in canaries if c and c in text]
    if leaked:
        raise CanaryLeak(f"a canary value survived redaction: {leaked[:1]} (redaction failed)")
    return out


def save(path: Path, data: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")
    return path
