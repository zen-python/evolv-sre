"""Structured open questions, with the limits that keep the loop from burning budget.

Spec v3.1.1 §4. A question the model cannot attach to a tool is dropped, not printed;
a question already answered by the ledger is skipped; the loop is capped; and the
report (and, in UX-2, propose_fix) always keep a slot.
"""

from __future__ import annotations

from typing import Any

from evolv.graph.subjects import normalize_kind, parse_target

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
        if answered(q, evidence):
            continue  # a covering tool already reported on this target
        calls.append({"tier": "T0", "tool": KIND_TO_TOOL[q["kind"]],
                      "args": {"target": q["target"]}})
    return calls, dropped


# What each tool actually returns. A question is answered only by evidence from a
# covering tool whose subjects include the question's target; text is never the test.
COVERAGE: dict[str, set[str]] = {
    "A0:triage": {"read_object", "events"},
    "triage_snapshot": {"read_object", "events"},
    "T0:pods_list": {"read_object", "logs"},
    "T0:events_list": {"events"},
    "T0:pods_log": {"logs"},
    "T0:metrics_top_pods": {"metrics"},
    "T0:endpoints_list": {"endpoints"},
}


def covers(source: str, kind: str, evidence: dict) -> bool:
    """Does this evidence item come from a tool that answers this kind of question?"""
    tiers = COVERAGE.get(source)
    if tiers is None:
        # A promoted tool declares its coverage through its manifest's api_calls; an
        # unknown source covers nothing, so it can never silently answer a question.
        tiers = COVERAGE.get(source.split(":")[-1], set())
    return kind in tiers


def answered(question: dict, evidence: list[dict]) -> bool:
    """Structural: a covering tool produced it, and its subject is the question's target."""
    target = parse_target(question["target"])
    for item in evidence:
        if not covers(item.get("source", ""), question["kind"], item):
            continue
        for ref in item.get("subjects") or []:
            if target is None or (
                normalize_kind(str(ref.get("kind", ""))) == target["kind"]
                and ref.get("name") == target["name"]
            ):
                return True
    return False


def may_loop(state: dict) -> bool:
    """Loop only with budget for another round plus the reserved tail."""
    budget = state.get("budget") or {}
    steps = int(state.get("steps", 0) or 0)
    limit = int(budget.get("steps_limit", 12) or 12)
    loops = int(state.get("question_loops", 0) or 0)
    return loops < MAX_LOOPS and steps + RESERVED_STEPS < limit


def record_loop(state: dict) -> dict[str, Any]:
    return {"question_loops": int(state.get("question_loops", 0) or 0) + 1}
