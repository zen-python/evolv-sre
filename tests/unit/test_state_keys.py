"""LangGraph drops any key a node returns that the state schema does not declare.

That silence has cost two bugs in this stage (`steps` written as a running total, and
`fix_rejections` vanishing). This test makes the contract explicit: a node may not
return a key the schema does not know.
"""

import ast
import pathlib

from evolv.graph.state import AgentState

NODES = pathlib.Path(__file__).parents[2] / "src" / "evolv" / "graph" / "nodes"


def _returned_keys(path: pathlib.Path) -> set[str]:
    """Top-level keys of each dict a function returns, not the dicts inside it.

    A node returns `{key: value}`; nested dicts are payload (an evidence item, a fix)
    and are not state keys.
    """
    tree = ast.parse(path.read_text())
    keys: set[str] = set()
    # The node is the innermost function a `make_*` returns; anything nested inside it
    # (a gather helper) returns payload, not state.
    for node_fn in [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name
        in (
            "intake",
            "triage_and_plan",
            "execute_tools",
            "synthesize_and_sandbox",
            "validate_findings",
            "propose_fix",
            "finalize_status",
            "reflect",
            "report",
            "commit_promoted_tool",
            "review_promotion",
        )
    ]:
        for node in _own_returns(node_fn):
            if not isinstance(node, ast.Return) or not isinstance(node.value, ast.Dict):
                continue
            if not isinstance(node.value, ast.Dict):
                continue
            for key in node.value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
    return keys


def test_every_key_a_node_returns_is_declared_in_the_state():
    declared = set(AgentState.__annotations__)
    offenders: dict[str, list[str]] = {}
    for path in sorted(NODES.glob("*.py")):
        unknown = sorted(_returned_keys(path) - declared)
        if unknown:
            offenders[path.name] = unknown
    assert not offenders, f"nodes return keys LangGraph will drop: {offenders}"


def _own_returns(func: ast.AST) -> list[ast.Return]:
    """Returns in this function's own body, not inside a nested helper."""
    out: list[ast.Return] = []

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue  # a nested function returns its own payload
            if isinstance(child, ast.Return):
                out.append(child)
            visit(child)

    visit(func)
    return out


def test_a_fail_closed_citation_routes_back_to_the_plan():
    """A subject-less citation is an error the loop can fix; it must not end the run."""
    from evolv.graph.builder import MAX_VALIDATION_LOOPS, route_after_validate

    state = {
        "validation_errors": ["cited evidence has no subject_refs: ['E1']"],
        "next_calls": [],
        "repair_attempts": 0,
    }
    assert route_after_validate(state) == "triage_and_plan"
    capped = {**state, "repair_attempts": MAX_VALIDATION_LOOPS}
    assert route_after_validate(capped) == "report", "the loop cap ends it at a status"
    spent = {**state, "inconclusive_reason": "steps"}
    assert route_after_validate(spent) == "report"
