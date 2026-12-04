"""report: final RCA, inconclusive when budgets ran out."""

from __future__ import annotations

from typing import Any

from evolv.graph.state import AgentState


def make_report(deps: Any):
    async def report(state: AgentState) -> dict:
        rca = dict(state.get("rca") or {})
        reason = state.get("inconclusive_reason")
        budget = state.get("budget") or {}
        # Tools are what the run did, not what the model said it did.
        rca["tools_used"] = deps.audit.tools_for(deps.run_id)
        rca.setdefault("cost", {})
        rca["cost"].update(
            {
                "steps": state.get("steps", 0),
                "llm_calls": budget.get("llm_calls", 0),
                "tool_calls": budget.get("tool_calls", 0),
                "sandbox_runs": budget.get("sandbox_runs", 0),
                "tokens": budget.get("tokens", 0),
                "tokens_estimated": budget.get("tokens_estimated", True),
                "status_line": deps.meter.status_line(
                    elapsed_s=max(
                        0.0, __import__("time").time() - (budget.get("started_at") or 0)
                    )
                ),
            }
        )
        if reason:
            rca["status"] = "inconclusive"
            rca["summary"] = (rca.get("summary") or "") + (
                f"\n\nInconclusive: budget exhausted ({reason}). Partial evidence is preserved."
            )
        rca.setdefault("status", "conclusive")
        deps.audit.write(
            "run.report",
            run_id=deps.run_id,
            cluster_fp=state.get("cluster_fp"),
            status=rca["status"],
            cls=(rca.get("root_cause") or {}).get("cls"),
            evidence_ids=rca.get("evidence_ids", []),
        )
        return {"rca": rca, "steps": 1}

    return report
