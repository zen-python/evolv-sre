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


class NoCanaries(RuntimeError):
    """A recording without canary values cannot be scanned, so it is not written."""


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    return value


def fixture(
    exchanges: list[dict],
    *,
    scenario: str,
    canaries: list[str] | None,
    accept_unscanned: bool = False,
) -> dict:
    """A replay fixture from recorded exchanges, or CanaryLeak if one escaped.

    Fails closed: with no canaries there is nothing to scan against, so the fixture is
    refused unless the operator explicitly accepts an unscanned one, and the fixture
    then says so in its own metadata.
    """
    if not canaries and not accept_unscanned:
        raise NoCanaries(
            "no canary values: pass --canary-file (or record a chaos scenario whose "
            "canaries are listed in expected.yaml), or --i-accept-unscanned-fixture"
        )
    out = {
        "scenario": scenario,
        "attempt": 1,
        "unscanned": not canaries,
        "exchanges": [
            {
                **e,
                "prompt": _redact(e.get("prompt", "")),
                "reply": _redact(e.get("reply")),
            }
            for e in exchanges
        ],
    }
    text = json.dumps(out)
    leaked = [c for c in canaries if c and c in text]
    if leaked:
        raise CanaryLeak(
            f"a canary value survived redaction: {leaked[:1]} (redaction failed)"
        )
    return out


def save(path: Path, data: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")
    return path


def canaries_for(canary_file: Path | None) -> list[str]:
    """Canary values from a file (one per line) or from the chaos scenarios' ground truth."""
    if canary_file is not None:
        return [
            line.strip()
            for line in Path(canary_file).read_text().splitlines()
            if line.strip()
        ]
    from evolv.chaos import expected

    out: list[str] = []
    for entry in expected():
        out.extend(entry.get("canaries") or [])
    return out
