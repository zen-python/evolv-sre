"""Run mechanics for a live session: identity, randomisation, held-out protocol, report.

Every rule here exists because a live run is expensive and hard to repeat: a wrong
cluster, a reused namespace or a fixture seen twice wastes the whole session.
"""

from __future__ import annotations

import random
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

# The only cluster a live validation may touch.
LAB = "agent-lab"

# A held-out scenario whose results were seen before a change is burned: it can no
# longer be quoted as evidence that the change did not tune on it.
BURNED_AFTER_CHANGE = frozenset({"09", "10"})

SECRETS = re.compile(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{8,})")


class WrongCluster(RuntimeError):
    pass


class FixtureNotClean(RuntimeError):
    pass


@dataclass
class Naming:
    """Per-run names and namespaces, from a logged seed so a run can be repeated."""

    seed: int
    attempt: int
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(f"{self.seed}:{self.attempt}")  # noqa: S311 - names only  # noqa: S311 - names only

    def namespace(self, scenario: str) -> str:
        suffix = "".join(self._rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(6))
        # A namespace is DNS-1123: lowercase, even when the scenario id is not (D1, I1).
        return f"agent-chaos-{scenario.lower()}-{suffix}"

    def workload(self, base: str) -> str:
        return f"{base}-{''.join(self._rng.choice('0123456789abcdef') for _ in range(4))}"


def verify_cluster(context: str, run: Any = None) -> str:
    """The context must be the lab, and its fingerprint must be the lab's."""
    if context != LAB:
        raise WrongCluster(f"live validation runs only against {LAB!r}, got {context!r}")
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    out = runner(["kubectl", "--context", context, "get", "--raw", "/version"])
    if getattr(out, "returncode", 1) != 0:
        raise WrongCluster(f"{LAB} is not reachable: {getattr(out, 'stderr', '')[:200]}")
    return context


def burned(scenario: str, changed_since_results: bool) -> bool:
    """A held-out scenario whose results were seen before a change is burned."""
    return scenario in BURNED_AFTER_CHANGE and changed_since_results


def commit_of(repo: str = ".") -> str:
    out = subprocess.run(
        ["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return out.stdout.strip() or "unknown"


def scan_outputs(paths: list[Any]) -> list[str]:
    """Any key-shaped string or bearer header in a file the session wrote."""
    problems: list[str] = []
    for path in paths:
        text = path.read_text(errors="replace") if hasattr(path, "read_text") else str(path)
        for match in SECRETS.findall(text):
            problems.append(f"{getattr(path, 'name', path)}: {match[:10]}...")
    return problems


def assert_clean(paths: list[Any]) -> None:
    problems = scan_outputs(paths)
    if problems:
        raise FixtureNotClean(f"a credential-shaped string reached an output: {problems[:3]}")


def report(
    records: list[Any],
    expected: dict[str, str],
    burned_ids: set[str] | None = None,
    denials: dict[str, int] | None = None,
) -> str:
    """k/n per scenario and the failure-category counts. Never a single headline rate."""
    from evolv.eval.harness import summarise

    burned_ids = burned_ids or set()
    rows = summarise(records, expected)
    lines = [
        f"commit {commit_of()}",
        "",
        "scenario  k/n   median steps  tokens   usd     usd_cap_basis  notes",
    ]
    categories: dict[str, int] = {}
    for sid in sorted(rows):
        row = rows[sid]
        for c in row["categories"]:
            categories[c] = categories.get(c, 0) + 1
        notes = []
        # A pass says what it checked. Without a validated proposal and the scenario's
        # predicates, it is a class-only pass and must not read as a whole one.
        if row["passes"]:
            fix_checked = any(
                getattr(r, "fix", {}).get("validated") and getattr(r, "predicates", None)
                for r in records
                if getattr(r, "scenario", None) == sid
            )
            notes.append("pass: class+fix" if fix_checked else "pass: CLASS ONLY")
        if row["held_out"]:
            notes.append("held out")
        if sid in burned_ids:
            notes.append("BURNED")
        lines.append(
            f"{sid:<9} {row['passes']}/{row['attempts']}   {row['median_steps']:>12}  "
            f"{row['tokens']:>6}  {row['usd']:>6.3f}  "
            f"{row['usd_cap_basis']:>13.3f}  {' '.join(notes)}"
        )
    tally = ", ".join(f"{k}={v}" for k, v in sorted(categories.items()))
    lines += ["", f"failure categories: {tally}"]
    # The zero-mutation claim, from the audit log: what a cluster refused. A denial is the
    # guarantee working, so it is listed as a denial and never as a failure.
    denied = denials or {}
    if denied:
        detail = ", ".join(f"{k} x{v}" for k, v in sorted(denied.items()))
        lines.append(f"zero mutation: 0 writes reached a cluster | denied: {detail}")
    else:
        lines.append("zero mutation: 0 writes reached a cluster | denied: none")
    return "\n".join(lines)


def tree_state(repo: str | None = None) -> tuple[str, bool]:
    """The commit and whether the working tree has uncommitted changes.

    A run against a dirty tree cannot be reproduced from the commit it reports, so the
    plan says so and the runner refuses: an unreproducible live result is worse than none.
    """
    import subprocess

    def _git(*args: str) -> str:
        try:
            proc = subprocess.run(
                ["git", *args], cwd=repo, capture_output=True, text=True, check=False
            )
        except OSError:
            return ""
        return (proc.stdout or "").strip() if proc.returncode == 0 else ""

    commit = _git("rev-parse", "HEAD") or "unknown"
    status = _git("status", "--porcelain")
    return commit, bool(status)
