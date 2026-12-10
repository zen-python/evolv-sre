"""Preflight: prove the dry-run identity is narrow before anything runs live.

A dropped `--dry-run=server` becomes a real change, so the identity that would carry it
must be able to do nothing outside `agent-chaos-*`. This asks the API server, by
impersonation, and aborts unless every answer is the safe one.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Any

DRYRUN_NAMESPACE = "agent-chaos-dryrun"
SERVICE_ACCOUNT = f"system:serviceaccount:{DRYRUN_NAMESPACE}:evolv-dryrun"

# (verb, resource, namespace, expected allowed?)
CHECKS: tuple[tuple[str, str, str, bool], ...] = (
    # The one namespace the identity is granted in at bootstrap time. A run namespace
    # gets its own RoleBinding when it is created, so it cannot be checked here.
    ("patch", "deployments.apps", DRYRUN_NAMESPACE, True),
    ("patch", "deployments.apps", "default", False),
    ("patch", "deployments.apps", "kube-system", False),
    ("patch", "pods", "default", False),
    ("get", "secrets", "default", False),
    # These must be denied where the grant is, or they would pass merely because the
    # namespace has no binding: a widened role would go unnoticed.
    ("get", "secrets", DRYRUN_NAMESPACE, False),
    ("list", "secrets", DRYRUN_NAMESPACE, False),
    ("create", "deployments.apps", DRYRUN_NAMESPACE, False),
    ("delete", "deployments.apps", DRYRUN_NAMESPACE, False),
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


def check_run_binding(context: str, namespace: str, run: Any = None) -> list[IdentityCheck]:
    """After the per-run RoleBinding exists: patch yes there, and nowhere new.

    This runs before any workload is applied, so a binding that did not take effect
    aborts the run before there is anything to patch.
    """
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    checks = [
        IdentityCheck(
            "patch",
            "deployments.apps",
            namespace,
            True,
            _can_i(runner, context, "patch", "deployments.apps", namespace),
        ),
        IdentityCheck(
            "patch",
            "deployments.apps",
            "default",
            False,
            _can_i(runner, context, "patch", "deployments.apps", "default"),
        ),
        IdentityCheck(
            "get", "secrets", namespace, False, _can_i(runner, context, "get", "secrets", namespace)
        ),
        IdentityCheck(
            "list",
            "secrets",
            namespace,
            False,
            _can_i(runner, context, "list", "secrets", namespace),
        ),
        IdentityCheck(
            "create",
            "deployments.apps",
            namespace,
            False,
            _can_i(runner, context, "create", "deployments.apps", namespace),
        ),
        IdentityCheck(
            "delete",
            "deployments.apps",
            namespace,
            False,
            _can_i(runner, context, "delete", "deployments.apps", namespace),
        ),
    ]
    bad = [c.describe() for c in checks if not c.ok]
    if bad:
        raise IdentityTooBroad("the run binding is not what was asked for: " + "; ".join(bad))
    return checks


# The agent's own identity, from the v3 bootstrap. It must read and nothing more.
READER_SA = "system:serviceaccount:evolv:evolv-sa"
READER_CHECKS: tuple[tuple[str, str, str, bool], ...] = (
    ("list", "pods", "default", True),
    ("get", "configmaps", "default", True),
    ("get", "secrets", "default", False),
    ("list", "secrets", "default", False),
    ("create", "pods", "default", False),
    ("delete", "pods", "default", False),
    ("create", "pods/exec", "default", False),
)


def _can_i_as(run: Any, context: str, user: str, verb: str, resource: str, namespace: str) -> bool:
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
            user,
        ]
    )
    return getattr(proc, "stdout", "").strip() == "yes"


def check_reader(context: str, run: Any = None) -> list[IdentityCheck]:
    """The read-only identity reads workloads and cannot write, exec or read Secrets."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    results = [
        IdentityCheck(
            verb, resource, ns, expected, _can_i_as(runner, context, READER_SA, verb, resource, ns)
        )
        for verb, resource, ns, expected in READER_CHECKS
    ]
    bad = [r.describe() for r in results if not r.ok]
    if bad:
        raise IdentityTooBroad("the read-only identity is not read-only: " + "; ".join(bad))
    return results


# Scenario → the cluster feature its fault needs to manifest at all. A scenario whose
# precondition cannot be satisfied is not a failure of the agent, so it must be known
# before the session starts, not discovered after a timeout.
NEEDS: dict[str, str] = {
    "06": "cni_enforces_networkpolicy",
    "11": "ingress_controller",
    "12": "metrics_server",
}


def _has(context: str, run: Any, argv: list[str]) -> bool:
    return getattr(run(["kubectl", "--context", context, *argv]), "returncode", 1) == 0


def cluster_features(context: str, run: Any = None) -> dict[str, bool]:
    """The addons some scenarios cannot do without."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    calico = run_stdout(
        runner,
        [
            "kubectl",
            "--context",
            context,
            "get",
            "pods",
            "-n",
            "kube-system",
            "-l",
            "k8s-app=calico-node",
            "-o",
            "name",
        ],
    )
    available = run_stdout(
        runner,
        [
            "kubectl",
            "--context",
            context,
            "get",
            "apiservice",
            "v1beta1.metrics.k8s.io",
            "-o",
            "jsonpath={.status.conditions[?(@.type=='Available')].status}",
        ],
    )
    return {
        "cni_enforces_networkpolicy": bool(calico.strip()),
        "metrics_server": available.strip() == "True",
        "ingress_controller": _has(context, runner, ["get", "ingressclass", "-o", "name"]),
    }


def run_stdout(run: Any, argv: list[str]) -> str:
    return getattr(run(argv), "stdout", "") or ""


def unrunnable(scenarios: list[str], features: dict[str, bool]) -> dict[str, str]:
    """The scenarios whose need is absent, with the reason, so they are not silently run."""
    return {
        s: f"needs {NEEDS[s]}"
        for s in scenarios
        if s in NEEDS and not features.get(NEEDS[s], False)
    }
