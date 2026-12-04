"""What counts as a pass: the class *and* the fix, plus the fault really being there.

"The dry run was accepted" is not "the answer was right". A run passes only when the
root-cause class matches and the proposed fix satisfies the scenario's predicate; and a
run whose precondition never held is reported as a broken scenario, not an agent
failure, so a fixture bug cannot be mistaken for a model bug.
"""

from __future__ import annotations

from collections.abc import Callable

# predicate name -> (patch, live object, expected) -> list of problems


def _oom_limit_covers_peak(patch: list[dict], live: dict, expected: dict) -> list[str]:
    """A memory limit at or above the peak the container was killed at."""
    from evolv.graph.numeric import parse_quantity

    peak = expected.get("peak_memory")
    if not peak:
        return ["no peak_memory recorded for this scenario"]
    problems = []
    seen = False
    for op in patch:
        if op.get("op") == "test" or not str(op.get("path", "")).endswith("limits/memory"):
            continue
        seen = True
        try:
            if parse_quantity(op["value"]) < parse_quantity(peak):
                problems.append(f"limit {op['value']} is below the observed peak {peak}")
        except (TypeError, ValueError):
            problems.append(f"limit {op['value']!r} is not a quantity")
    if not seen:
        problems.append("the fix does not change a memory limit")
    return problems


def _targets_owner(patch: list[dict], live: dict, expected: dict) -> list[str]:
    """The fix targets the object the scenario names."""
    want = expected.get("target", "")
    _kind, _, name = want.partition("/")[2].partition("/")
    target = (live or {}).get("fix_target") or expected.get("fix_target") or {}
    if not target:
        return []  # an operator action may carry no patch target; checked elsewhere
    if target.get("name") != name:
        return [f"fix targets {target.get('name')!r}, expected {name!r}"]
    return []


PREDICATES: dict[str, Callable[[list[dict], dict, dict], list[str]]] = {
    "oom_limit_covers_peak": _oom_limit_covers_peak,
    "targets_owner": _targets_owner,
}


def fix_problems(patch: list[dict], live: dict, expected: dict) -> list[str]:
    """Every predicate the scenario declares, checked against the proposed patch."""
    problems: list[str] = []
    for name in expected.get("fix_predicates") or []:
        fn = PREDICATES.get(name)
        if fn is None:
            problems.append(f"unknown predicate {name!r}")
            continue
        problems += fn(patch, live, expected)
    return problems


def passes(out: dict, expected: dict, live: dict | None = None) -> tuple[bool, list[str]]:
    """Class and fix must both hold; a missing precondition is not a pass or a fail."""
    rca = out.get("rca") or {}
    problems: list[str] = []
    if (rca.get("root_cause") or {}).get("cls") != expected.get("cls"):
        problems.append(
            f"class {(rca.get('root_cause') or {}).get('cls')!r} != {expected.get('cls')!r}"
        )
    patch = (out.get("fix") or {}).get("patch") or []
    # The live object carries the proposal's target, so a predicate can check it.
    context = {
        **(live or {}),
        "fix_target": out.get("fix_target") or (out.get("fix") or {}).get("target") or {},
    }
    problems += fix_problems(patch, context, expected)
    return (not problems), problems


def precondition_ok(observed: dict, expected: dict) -> tuple[bool, str]:
    """Is the fault really there before the agent runs?"""
    want = expected.get("precondition") or {}
    for key, value in want.items():
        if observed.get(key) != value:
            return False, f"precondition {key}={value!r} but observed {observed.get(key)!r}"
    return True, ""
