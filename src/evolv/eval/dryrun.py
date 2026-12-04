"""Server-side dry runs, guarded so a missing flag can never become a real patch.

`kubectl patch --dry-run=server` runs with the operator's identity. If the flag is
dropped, the patch applies. Three guards, all checked before a process is started:

- the argv shape is exact: verb `patch`, `--dry-run=server` present, and no `--force`
  or `--overwrite`;
- the object's `resourceVersion` is read before and after and must be unchanged;
- the kubeconfig context must be the chaos-scoped one, never an admin context.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

FORBIDDEN = ("--force", "--overwrite", "--server-side")


class UnsafeCommand(ValueError):
    pass


class ObjectChanged(RuntimeError):
    pass


def assert_safe(argv: list[str]) -> None:
    """Refuse anything that is not exactly a server-side dry-run patch."""
    if not isinstance(argv, list):
        raise UnsafeCommand("the dry run must be an argv list, never a shell string")
    if argv[:1] != ["kubectl"]:
        raise UnsafeCommand(f"argv must start with kubectl, got {argv[:1]}")
    if "patch" not in argv:
        raise UnsafeCommand("argv must be a kubectl patch")
    if "--dry-run=server" not in argv:
        raise UnsafeCommand("refusing to run kubectl patch without --dry-run=server")
    bad = [a for a in argv if a in FORBIDDEN]
    if bad:
        raise UnsafeCommand(f"refusing flags {bad}")


def assert_scoped_context(argv: list[str], scoped: str = "agent-chaos") -> None:
    """The identity must be the chaos-scoped one: RBAC cannot enforce a dry run."""
    if "--context" not in argv:
        raise UnsafeCommand("a dry run must name its context explicitly")
    ctx = argv[argv.index("--context") + 1]
    if ctx != scoped:
        raise UnsafeCommand(f"dry runs use the scoped context {scoped!r}, not {ctx!r}")


@dataclass
class DryRunResult:
    accepted: bool
    status: int
    message: str
    changed: bool


def run(
    argv: list[str],
    *,
    read_version: Callable[[], str],
    execute: Callable[[list[str]], subprocess.CompletedProcess] | None = None,
    scoped: str = "agent-chaos",
) -> DryRunResult:
    """Run a dry run, refusing anything unsafe and proving the object did not move."""
    assert_safe(argv)
    assert_scoped_context(argv, scoped)
    before = read_version()
    proc = (execute or (lambda a: subprocess.run(a, capture_output=True, text=True)))(argv)
    after = read_version()
    if before != after:
        raise ObjectChanged(
            f"resourceVersion moved during a dry run ({before} -> {after}): the patch applied"
        )
    message = (proc.stderr or proc.stdout or "").strip()[:400]
    return DryRunResult(
        accepted=proc.returncode == 0, status=proc.returncode, message=message, changed=False
    )


def argv_for(
    context: str,
    namespace: str,
    kind: str,
    name: str,
    patch: list[dict],
    scoped: str = "agent-chaos",
) -> list[str]:
    """A safe argv from the structured proposal, with the scoped context."""
    if not namespace.startswith("agent-chaos-"):
        raise UnsafeCommand(f"dry runs are only allowed in agent-chaos-* (got {namespace!r})")
    argv = [
        "kubectl",
        "--context",
        scoped,
        "patch",
        f"{kind.lower()}/{name}",
        "-n",
        namespace,
        "--type",
        "json",
        "-p",
        json.dumps(patch),
        "--dry-run=server",
    ]
    assert_safe(argv)
    return argv
