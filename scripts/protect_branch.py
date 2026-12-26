"""Pre-commit hook: refuse commits made directly on main or develop."""

from __future__ import annotations

import subprocess
import sys

PROTECTED = frozenset({"main", "develop"})


class ProtectedBranch(RuntimeError):
    pass


def guard(branch: str) -> str:
    branch = branch.strip().removeprefix("refs/heads/")
    if branch in PROTECTED:
        raise ProtectedBranch(
            f"refusing to commit on {branch!r}: every change lands through a pull request; "
            "use `git switch -c fix/<topic>`"
        )
    return branch


def current_branch(run=subprocess.run) -> str:
    proc = run(
        ["git", "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True, check=False
    )
    return proc.stdout.strip()


def main() -> int:
    try:
        guard(current_branch())
    except ProtectedBranch as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
