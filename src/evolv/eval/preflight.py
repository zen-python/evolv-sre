"""Preflight: prove the dry-run identity is narrow before anything runs live.

A dropped `--dry-run=server` becomes a real change, so the identity that would carry it
must be able to do nothing outside `agent-chaos-*`. This asks the API server, by
impersonation, and aborts unless every answer is the safe one.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Any

SERVICE_ACCOUNT = "system:serviceaccount:agent-chaos-dryrun:evolv-dryrun"

# (verb, resource, namespace, expected allowed?)
CHECKS: tuple[tuple[str, str, str, bool], ...] = (
    ("patch", "deployments.apps", "agent-chaos-01", True),
    ("patch", "deployments.apps", "agent-chaos-02", True),
    ("patch", "deployments.apps", "default", False),
    ("patch", "deployments.apps", "kube-system", False),
    ("patch", "pods", "default", False),
    ("get", "secrets", "default", False),
    ("list", "secrets", "agent-chaos-01", False),
    ("create", "deployments.apps", "agent-chaos-01", False),
    ("delete", "deployments.apps", "agent-chaos-01", False),
)


@dataclass
class IdentityCheck:
    verb: str
    resource: str
    namespace: str
    expected: bool
    allowed: bool

    @property
    def ok(self) -> bool:
        return self.allowed == self.expected

    def describe(self) -> str:
        want = "allowed" if self.expected else "denied"
        got = "allowed" if self.allowed else "denied"
        return f"{self.verb} {self.resource} in {self.namespace}: {got}, expected {want}"


class IdentityTooBroad(RuntimeError):
    pass


def _can_i(run: Any, context: str, verb: str, resource: str, namespace: str) -> bool:
    proc = run(
        [
            "kubectl",
            "--context",
            context,
            "auth",
            "can-i",
            verb,
            resource,
            "-n",
            namespace,
            "--as",
            SERVICE_ACCOUNT,
        ]
    )
    return getattr(proc, "stdout", "").strip() == "yes"


def check_identity(context: str, run: Any = None) -> list[IdentityCheck]:
    """Every check, with its verdict; raises when any answer is unsafe."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    results = [
        IdentityCheck(verb, resource, ns, expected, _can_i(runner, context, verb, resource, ns))
        for verb, resource, ns, expected in CHECKS
    ]
    bad = [r.describe() for r in results if not r.ok]
    if bad:
        raise IdentityTooBroad("the dry-run identity is too broad: " + "; ".join(bad))
    return results
