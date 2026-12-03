"""intake: resolve context and policy, fingerprint the cluster, set budgets."""

from __future__ import annotations

from typing import Any

from evolv.cluster import get_context
from evolv.graph.state import AgentState, new_budget
from evolv.policy import ClusterPolicy


def make_intake(deps: Any):
    async def intake(state: AgentState) -> dict:
        context = state.get("context") or deps.context
        policy: ClusterPolicy = deps.policy.for_context(context)
        fp = await deps.fingerprint(context)
        budget = new_budget(
            policy.max_steps, deps.max_tool_calls, policy.max_tokens, policy.wall_clock_s
        )
        info = get_context(context)
        return {
            "context": context,
            "cluster_fp": fp,
            "tier": policy.tier,
            "budget": budget,
            "steps": 0,
            "repair_attempts": 0,
            "validation_errors": [],
            "seen_calls": [],
            "tool_output_chars": 0,
            "notes": [
                f"scope: namespace={state.get('namespace')} target={state.get('target')} "
                f"server={info.server if info else 'unknown'}"
            ],
        }

    return intake
