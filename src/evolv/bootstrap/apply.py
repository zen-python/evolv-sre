"""Bootstrap: preflight, dry-run, confirm, apply, verify by impersonation, record."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from evolv.k8scli import Step, confirm_tier, kubectl

__all__ = ["Step", "dry_run", "manifests", "preflight", "record", "remove", "run", "verify"]

RBAC_DIR = Path(__file__).resolve().parents[3] / "deploy" / "rbac"
FIELD_MANAGER = "evolv"

CHECKS = [
    (True, "list", "pods", ""),
    (False, "get", "secrets", ""),
    (False, "create", "pods", ""),
    (False, "update", "deployments", "apps"),
    (False, "delete", "pods", ""),
    (False, "create", "pods/exec", ""),
]


def _kubectl(context: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return kubectl(context, *args, stdin=stdin)


def preflight(context: str) -> Step:
    res = _kubectl(context, "auth", "can-i", "create", "namespaces")
    return Step(
        "preflight",
        res.returncode == 0 and "yes" in res.stdout.lower(),
        res.stdout.strip() or res.stderr.strip(),
    )


def manifests() -> str:
    return (RBAC_DIR / "reader.yaml").read_text()


def dry_run(context: str) -> Step:
    # Client-side: the manifest creates the `evolv` namespace, which does not exist
    # yet, so a server-side dry-run fails with NotFound before anything is applied.
    res = _kubectl(
        context,
        "apply",
        "--dry-run=client",
        "-f",
        "-",
        stdin=manifests(),
    )
    return Step("dry-run", res.returncode == 0, res.stderr.strip() or res.stdout.strip())


def apply(context: str) -> Step:
    res = _kubectl(
        context,
        "apply",
        "--server-side",
        f"--field-manager={FIELD_MANAGER}",
        "-f",
        "-",
        stdin=manifests(),
    )
    return Step("apply", res.returncode == 0, res.stderr.strip() or res.stdout.strip())


def verify(context: str, namespace: str = "evolv", sa: str = "evolv-sa") -> list[Step]:
    """Impersonate the SA and assert the exact can-i matrix."""
    steps = []
    for want, verb, resource, group in CHECKS:
        args = ["auth", "can-i", verb, resource, f"--as=system:serviceaccount:{namespace}:{sa}"]
        if group:
            args += ["--group", group]
        res = _kubectl(context, *args)
        got = "yes" in res.stdout.lower()
        steps.append(
            Step(
                f"can-i {verb} {resource}",
                got == want,
                f"expected {'yes' if want else 'no'}, got {res.stdout.strip()}",
            )
        )
    return steps


def remove(context: str) -> Step:
    res = _kubectl(context, "delete", "--ignore-not-found", "-f", "-", stdin=manifests())
    return Step("remove", res.returncode == 0, res.stderr.strip() or res.stdout.strip())


def record(context: str, cluster_fp: str, clusters_dir: Path, server: str) -> Path:
    """Non-secret cluster record only."""
    clusters_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = clusters_dir / f"{cluster_fp}.yaml"
    path.write_text(
        yaml.safe_dump(
            {"context": context, "server": server, "fingerprint": cluster_fp, "bootstrapped": True}
        )
    )
    path.chmod(0o600)
    return path


def run(context: str, tier: str, confirm: str | None) -> list[Step]:
    """Full bootstrap. Typed confirmation is required for non-local tiers."""
    steps = [preflight(context)]
    if not steps[-1].ok:
        return steps
    steps.append(dry_run(context))
    if not steps[-1].ok:
        return steps
    blocked = confirm_tier(context, tier, confirm)
    if blocked is not None:
        steps.append(blocked)
        return steps
    steps.append(apply(context))
    if steps[-1].ok:
        steps.extend(verify(context))
    return steps
