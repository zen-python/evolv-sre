"""Committed fixtures are scanned for canaries and secret-shaped strings."""

import re
from pathlib import Path

FIXTURES = Path(__file__).parents[1] / "fixtures"
SECRETS = re.compile(
    r"(?i)(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(password|token|secret)\s*[=:]\s*[A-Za-z0-9/+_-]{12,})"
)


def test_no_fixture_carries_a_canary_or_a_secret_shape():
    from evolv.eval.record import canaries_for

    canaries = canaries_for(None)
    offenders = []
    for path in FIXTURES.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(errors="replace")
        hits = [c for c in canaries if c in text] + SECRETS.findall(text)
        if hits:
            offenders.append(f"{path.name}: {hits[:2]}")
    assert not offenders, f"fixtures must be scanned clean: {offenders}"
