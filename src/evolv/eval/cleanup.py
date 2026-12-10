"""Every namespace a run creates is labelled with its run ID, so nothing is left behind.

A crash, a Ctrl+C or a kill all skip the normal cleanup. Labelling lets a later
`esri live cleanup` find what survived and delete it by label, without guessing.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Any

LABEL = "evolv.io/run-id"


def namespace_manifest(name: str, run_id: str) -> dict:
    """A namespace that says which run created it."""
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": name, "labels": {LABEL: run_id, "evolv.io/chaos": "true"}},
    }


@dataclass
class CleanupResult:
    deleted: list[str]
    failed: list[str]


def _run(argv: list[str]) -> Any:
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def leftovers(context: str, runner: Any = None) -> list[str]:
    """Namespaces carrying a run label, whatever process created them."""
    proc = (runner or _run)(
        [
            "kubectl",
            "--context",
            context,
            "get",
            "namespaces",
            "-l",
            LABEL,
            "-o",
            "jsonpath={.items[*].metadata.name}",
        ]
    )
    return [n for n in getattr(proc, "stdout", "").split() if n]


def cleanup(context: str, run_id: str | None = None, runner: Any = None) -> CleanupResult:
    """Delete labelled namespaces, all of them or just this run's."""
    runner = runner or _run
    names = [] if run_id else leftovers(context, runner)
    if run_id:
        selector = f"{LABEL}={run_id}"
        proc = runner(
            [
                "kubectl",
                "--context",
                context,
                "get",
                "namespaces",
                "-l",
                selector,
                "-o",
                "jsonpath={.items[*].metadata.name}",
            ]
        )
        names = [n for n in getattr(proc, "stdout", "").split() if n]
    # Two conditions, both required: the run label AND the chaos prefix. A labelled
    # namespace with another name, or a chaos namespace without the label, is never
    # deleted by this command.
    names = [n for n in names if n.startswith("agent-chaos-")]
    deleted, failed = [], []
    for name in names:
        proc = runner(
            ["kubectl", "--context", context, "delete", "namespace", name, "--wait=false"]
        )
        (deleted if getattr(proc, "returncode", 1) == 0 else failed).append(name)
    return CleanupResult(deleted, failed)


def may_delete(name: str, labels: dict[str, str] | None) -> bool:
    """The two conditions, as a predicate the tests can ask directly."""
    return name.startswith("agent-chaos-") and bool((labels or {}).get(LABEL))
