"""kubectl as a subprocess: the one place admin argv is built and run.

Bootstrap and chaos both act with the operator's admin identity; the agent's own
investigation never comes through here (it goes over the broker). Keeping the
mechanics neutral lets the TUI drive both without importing the bootstrap package,
which graph code is forbidden to touch.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass
class Step:
    name: str
    ok: bool
    detail: str = ""


def kubectl(context: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", "--context", context, *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def confirm_tier(context: str, tier: str, confirm: str | None) -> Step | None:
    """Typed confirmation for every tier the policy does not treat as local."""
    from evolv.policy import allows_mutation

    if allows_mutation(tier) or confirm == context:
        return None
    return Step("confirm", False, f"type the context name '{context}' to proceed")
