"""Smoke criteria are about plumbing, not correctness.

A smoke run answers "does the machinery work end to end?". The agent being right is a
bonus; a written record, a clean prompt log, a verified cleanup, spend under the cap and
a dry run that ran (or refused with a reason) are the gate.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        mark = "ok  " if self.ok else "FAIL"
        return f"[{mark}] {self.name}{(': ' + self.detail) if self.detail else ''}"


def checklist(
    *,
    record: dict | None,
    prompt_log: list[str],
    canary_problems: list[str],
    namespace_gone: bool,
    spent_usd: float,
    cap_usd: float,
    dry_run: dict | None,
) -> list[Check]:
    """The five plumbing checks, in order, each with what it saw."""
    return [
        Check(
            "a RunRecord was written",
            bool(record),
            f"scenario {record.get('scenario')}" if record else "none",
        ),
        Check(
            "the prompt log exists and is clean",
            bool(prompt_log) and not canary_problems,
            f"{len(prompt_log)} prompt(s)"
            + (f", {len(canary_problems)} problem(s)" if canary_problems else ""),
        ),
        Check("cleanup verified: the namespace is gone", namespace_gone),
        Check("spend under the cap", spent_usd <= cap_usd, f"${spent_usd:.4f} of ${cap_usd:.2f}"),
        Check(
            "the dry run ran or refused with a reason",
            bool(dry_run),
            (dry_run or {}).get("detail", "not attempted"),
        ),
    ]


def passed(checks: list[Check]) -> bool:
    return all(c.ok for c in checks)
