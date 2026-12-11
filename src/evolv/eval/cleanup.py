"""Every namespace a run creates is labelled with its run ID, so nothing is left behind.

A crash, a Ctrl+C or a kill all skip the normal cleanup. Labelling lets a later
`esri live cleanup` find what survived and delete it by label, without guessing.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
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
    remaining: list[str] = field(default_factory=list)
    waited_s: float = 0.0

    @property
    def converged(self) -> bool:
        """Every namespace is gone: deleted, and nothing still Terminating."""
        return not self.remaining and not self.failed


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


def wait_gone(
    context: str,
    names: list[str],
    *,
    timeout_s: float = 180.0,
    interval_s: float = 5.0,
    runner: Any = None,
    sleep: Any = None,
    clock: Any = None,
    on_progress: Any = None,
) -> tuple[list[str], float]:
    """Poll until the namespaces are gone. Returns what is left and how long it took.

    `kubectl delete --wait=false` returns before the namespace is gone, and a namespace
    can sit in Terminating for minutes. Reporting `deleted` without waiting is how smoke A
    left `agent-chaos-02-biywha` behind while saying it had cleaned up.
    """
    import time

    runner = runner or _run
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    start = clock()
    left = list(names)
    while left:
        elapsed = clock() - start
        if elapsed >= timeout_s:
            return left, elapsed
        if on_progress is not None:
            on_progress(f"waiting: {len(left)} still Terminating after {elapsed:.0f}s")
        sleep(interval_s)
        proc = runner(
            [
                "kubectl",
                "--context",
                context,
                "get",
                "namespaces",
                "-o",
                "jsonpath={.items[*].metadata.name}",
            ]
        )
        present = set(getattr(proc, "stdout", "").split())
        left = [n for n in left if n in present]
    return [], clock() - start


def cleanup(
    context: str,
    run_id: str | None = None,
    runner: Any = None,
    wait: bool = True,
    timeout_s: float = 180.0,
    interval_s: float = 5.0,
    on_progress: Any = None,
    sleep: Any = None,
    clock: Any = None,
) -> CleanupResult:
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
    if not wait or not deleted:
        return CleanupResult(deleted, failed)
    remaining, waited = wait_gone(
        context,
        deleted,
        timeout_s=timeout_s,
        interval_s=interval_s,
        runner=runner,
        on_progress=on_progress,
        sleep=sleep,
        clock=clock,
    )
    return CleanupResult(deleted, failed, remaining=remaining, waited_s=waited)


def may_delete(name: str, labels: dict[str, str] | None) -> bool:
    """The two conditions, as a predicate the tests can ask directly."""
    return name.startswith("agent-chaos-") and bool((labels or {}).get(LABEL))
