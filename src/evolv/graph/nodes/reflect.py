"""reflect: draft a runbook entry and pick at most one promotion candidate."""

from __future__ import annotations

from typing import Any

from evolv.graph.state import AgentState
from evolv.memory.runbooks import Runbook
from evolv.tools.promote import Candidate


def make_reflect(deps: Any):
    async def reflect(state: AgentState) -> dict:
        rca = state.get("rca") or {}
        rc = rca.get("root_cause") or {}
        rb = Runbook(
            cluster_fp=state["cluster_fp"],
            signature=state.get("signature", ""),
            symptom=state.get("symptom", "")[:300],
            root_cause_class=rc.get("cls", ""),
            evidence_summary=(rca.get("summary") or "")[:500],
            tools_used=[e["source"] for e in state.get("evidence", [])][:10],
            verified=False,
        )
        deps.runbooks.upsert(rb)
        candidate = None
        scripts = [s for s in state.get("ephemeral_scripts", []) if s.get("exit_code") == 0]
        cited = set(rca.get("evidence_ids") or [])
        for s in scripts:
            if cited & set(s.get("evidence_ids") or []):
                candidate = Candidate(
                    name=s.get("name", ""),
                    description=s.get("description", ""),
                    script=s.get("code", ""),
                    params=s.get("params", {}),
                    api_calls=s.get("api_calls", []),
                    incident=state.get("signature", ""),
                    cluster_fp=state["cluster_fp"],
                    model=deps.model,
                    cited_in_rca=True,
                    original_output=s.get("stdout", ""),
                    fixture={"items": [{"metadata": {"name": "default-deny"}}]},
                ).__dict__
                break
        return {
            "proposed_tool": candidate,
            "steps": state.get("steps", 0) + 1,
            "notes": [
                *state.get("notes", []),
                f"runbook saved for {rb.signature}; candidate={bool(candidate)}",
            ],
        }

    return reflect
