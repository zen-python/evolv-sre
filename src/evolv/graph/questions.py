"""Structured open questions, with the limits that keep the loop from burning budget.

Spec v3.1.1 §4. A question the model cannot attach to a tool is dropped, not printed;
a question already answered by the ledger is skipped; the loop is capped; and the
report (and, in UX-2, propose_fix) always keep a slot.
"""

from __future__ import annotations

import re
from typing import Any

# kind -> the tool a question of that kind needs. A kind absent here is dropped.
KIND_TO_TOOL = {
    "read_object": "pods_list",
    "events": "events_list",
    "logs": "pods_log",
    "metrics": "metrics_top_pods",
    "endpoints": "endpoints_list",
}

MAX_LOOPS = 2
RESERVED_STEPS = 2  # report, and the slot propose_fix takes in UX-2


def normalize(question: dict) -> dict | None:
    """A question is usable only with a kind we can map and a target we can name."""
    kind = str(question.get("kind") or "").strip().lower()
    target = str(question.get("target") or "").strip()
    if kind not in KIND_TO_TOOL or not target:
        return None
    return {"kind": kind, "target": target, "question": str(question.get("question") or "")}


def to_calls(questions: list[dict], evidence: list[dict]) -> tuple[list[dict], list[str]]:
    """Turn questions into tool calls, dropping the ones the ledger already answers."""
    answered = " ".join(e.get("excerpt", "") for e in evidence).lower()
    calls: list[dict] = []
    dropped: list[str] = []
    seen: set[tuple[str, str]] = set()
    for raw in questions or []:
        q = normalize(raw if isinstance(raw, dict) else {"question": str(raw)})
        if q is None:
            dropped.append(str(raw)[:120])
            continue
        key = (q["kind"], q["target"])
        if key in seen:
            continue
        seen.add(key)
        if _answered(q, answered):
            continue  # the ledger already answers it
        calls.append({"tier": "T0", "tool": KIND_TO_TOOL[q["kind"]],
                      "args": {"target": q["target"]}})
    return calls, dropped


def _answered(question: dict, answered: str) -> bool:
    """Has the ledger answered this question, not merely mentioned its target?

    A triage excerpt naming the object does not answer "what is its limit"; the
    question's own words, or the kind's characteristic fact, must appear.
    """
    target = question["target"].lower()
    if target not in answered:
        return False
    words = [w for w in re.findall(r"[a-z]{4,}", question.get("question", "").lower())]
    kind_markers = {
        "metrics": ("usage", "memory", "cpu", "milli", "mi", "%", "top"),
        "events": ("event", "reason", "warning"),
        "logs": ("log", "stdout", "stderr", "error"),
        "endpoints": ("endpoint", "subset", "address"),
        "read_object": ("limits", "requests", "selector", "spec", "replicas"),
    }
    # The question's own words, or a fact the kind is specifically about. A bare
    # "limit" in a triage line does not answer "what is the configured limit".
    specific = [m for m in kind_markers.get(question["kind"], ()) if m in ("usage", "top", "%",
                                                                         "stdout", "subset")]
    return any(m in answered for m in words + specific)


def may_loop(state: dict) -> bool:
    """Loop only with budget for another round plus the reserved tail."""
    budget = state.get("budget") or {}
    steps = int(state.get("steps", 0) or 0)
    limit = int(budget.get("steps_limit", 12) or 12)
    loops = int(state.get("question_loops", 0) or 0)
    return loops < MAX_LOOPS and steps + RESERVED_STEPS < limit


def record_loop(state: dict) -> dict[str, Any]:
    return {"question_loops": int(state.get("question_loops", 0) or 0) + 1}
