"""review_promotion: prepares the review data, then interrupts.

Nothing with side effects runs before interrupt(): a resumed node re-executes from
its first line.
"""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt

from evolv.graph.state import AgentState
from evolv.tools.manifest import Param
from evolv.tools.promote import Candidate, run_gates


def make_review(deps: Any):
    async def review_promotion(state: AgentState) -> dict:
        raw = state.get("proposed_tool")
        if not raw:
            return {"review_decision": {"action": "defer", "note": "no candidate"}}
        cand = Candidate(
            **{
                **raw,
                "params": {
                    k: Param(**v) if isinstance(v, dict) else v
                    for k, v in raw.get("params", {}).items()
                },
            }
        )
        gates = await run_gates(cand, deps.run_gates_runner)
        payload = {
            "kind": "tool_promotion",
            "tool": cand.name,
            "description": cand.description,
            "diff": _unified_diff(cand.script),
            "script": cand.script,
            "api_calls": cand.api_calls,
            "provenance": {
                "incident": cand.incident,
                "cluster_fp": cand.cluster_fp,
                "model": cand.model,
            },
            "gates": gates.results,
            "gates_passed": gates.passed,
            "instructions": "y approve, n reject, e edit, d defer",
        }
        decision = interrupt(payload)
        if not isinstance(decision, dict) or decision.get("action") not in (
            "approve",
            "reject",
            "edit",
            "defer",
        ):
            decision = {"action": "reject", "note": "unrecognized resume payload"}
        if decision["action"] == "edit":
            # The edited script is the candidate from here on: route_after_review sends
            # an edit back here, and the next interrupt shows the new diff and gates.
            code = decision.get("code") or ""
            if not isinstance(code, str) or not code.strip():
                decision = {"action": "reject", "note": "edit carried no script"}
            else:
                # The proposal is rewritten too: commit_promoted_tool reads it, and the
                # operator's text is what must land in the registry.
                updated = {**raw, "script": code}
                payload = {**payload, "diff": _unified_diff(code), "script": code}
                return {
                    "review_decision": decision,
                    "promotion_gates": gates.results,
                    "proposed_tool": updated,
                }
        return {"review_decision": decision, "promotion_gates": gates.results}

    return review_promotion


def _unified_diff(code: str) -> str:
    """The ephemeral original is the baseline; a promotion adds the whole file."""
    import difflib

    return "".join(
        difflib.unified_diff(
            [], code.splitlines(keepends=True), fromfile="/dev/null", tofile="promoted/run.py"
        )
    )


def route_after_review(state: AgentState) -> str:
    decision = state.get("review_decision") or {}
    action = decision.get("action")
    if action == "approve" and (
        state.get("promotion_gates")
        and all(v.startswith("pass") for v in state["promotion_gates"].values())
    ):
        return "commit_promoted_tool"
    if action == "edit":
        return "review_promotion"
    return "report"
