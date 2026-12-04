"""Graph wiring. Bounded loops, one interrupt, side effects only after resume."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from evolv.graph.nodes.commit import make_commit
from evolv.graph.nodes.execute import make_execute
from evolv.graph.nodes.finalize import make_finalize
from evolv.graph.nodes.intake import make_intake
from evolv.graph.nodes.plan import make_plan
from evolv.graph.nodes.propose import make_propose
from evolv.graph.nodes.reflect import make_reflect
from evolv.graph.nodes.report import make_report
from evolv.graph.nodes.review import make_review, route_after_review
from evolv.graph.nodes.synthesize import make_synthesize
from evolv.graph.nodes.validate import make_validate
from evolv.graph.state import AgentState

MAX_VALIDATION_LOOPS = 2


def route_after_plan(state: AgentState) -> str:
    if state.get("inconclusive_reason"):
        return "report"
    if state.get("next_calls"):
        return "execute_tools"
    return "synthesize_and_sandbox"


def route_after_execute(state: AgentState) -> str:
    if state.get("inconclusive_reason"):
        return "report"
    return (
        "synthesize_and_sandbox" if state.get("capability_gap") else "validate_findings"
    )


def route_after_synthesize(state: AgentState) -> str:
    if state.get("validation_errors") and state.get("repair_attempts", 0) < 2:
        return "synthesize_and_sandbox"
    if state.get("inconclusive_reason"):
        return "report"
    return "validate_findings"


def route_after_validate(state: AgentState) -> str:
    errors = state.get("validation_errors") or []
    if not errors:
        return "propose_fix"
    if (
        state.get("inconclusive_reason")
        or state.get("repair_attempts", 0) >= MAX_VALIDATION_LOOPS
    ):
        return "report"
    if state.get("next_calls"):
        # The gate turned open questions into tool calls: answer them.
        return "execute_tools"
    return "triage_and_plan"


def build_graph(deps: Any, checkpointer: Any = None):
    g = StateGraph(AgentState)
    g.add_node("intake", make_intake(deps))
    g.add_node("triage_and_plan", make_plan(deps))
    g.add_node("execute_tools", make_execute(deps))
    g.add_node("synthesize_and_sandbox", make_synthesize(deps))
    g.add_node("validate_findings", make_validate(deps))
    g.add_node("propose_fix", make_propose(deps))
    g.add_node("finalize_status", make_finalize(deps))
    g.add_node("reflect", make_reflect(deps))
    g.add_node("review_promotion", make_review(deps))
    g.add_node("commit_promoted_tool", make_commit(deps))
    g.add_node("report", make_report(deps))

    g.add_edge(START, "intake")
    g.add_edge("intake", "triage_and_plan")
    g.add_conditional_edges(
        "triage_and_plan",
        route_after_plan,
        ["execute_tools", "synthesize_and_sandbox", "report"],
    )
    g.add_conditional_edges(
        "execute_tools",
        route_after_execute,
        ["synthesize_and_sandbox", "validate_findings", "report"],
    )
    g.add_conditional_edges(
        "synthesize_and_sandbox",
        route_after_synthesize,
        ["synthesize_and_sandbox", "validate_findings", "report"],
    )
    g.add_conditional_edges(
        "validate_findings",
        route_after_validate,
        ["propose_fix", "triage_and_plan", "report"],
    )
    g.add_edge("propose_fix", "finalize_status")
    g.add_edge("finalize_status", "reflect")
    g.add_conditional_edges(
        "reflect",
        lambda s: "review_promotion" if s.get("proposed_tool") else "report",
        ["review_promotion", "report"],
    )
    g.add_conditional_edges(
        "review_promotion",
        route_after_review,
        ["commit_promoted_tool", "review_promotion", "report"],
    )
    g.add_edge("commit_promoted_tool", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)
