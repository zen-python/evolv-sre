"""validate_findings: deterministic gate between the model and the report."""

from __future__ import annotations

from typing import Any

from evolv.graph.evidence import truncate, validate_rca
from evolv.graph.state import AgentState, budget_exhausted

RCA_PROMPT = """\
Symptom: {symptom}
Hypotheses: {hypotheses}
Evidence (cite ids exactly):
{evidence}

Return JSON only, matching this schema:
{{"summary": "...", "root_cause": {{"cls": "...", "resource": "kind/name", "detail": "..."}},
 "confidence": 0.0-1.0, "evidence_ids": ["E..."], "ruled_out": ["..."],
 "blast_radius": "...", "suggested_fix": {{"description": "...", "patch_diff": "...",
 "dry_run_command": "kubectl ... --dry-run=server"}}, "verification_steps": ["..."],
 "rollback_note": "...", "follow_ups": ["..."], "tools_used": ["..."]}}
Every claim must cite an existing evidence id. If the workload is healthy, use cls
"healthy" and an empty suggested_fix description of "none: no fault found".
"""


def make_validate(deps: Any):
    async def validate_findings(state: AgentState) -> dict:
        prompt = RCA_PROMPT.format(
            symptom=state.get("symptom", ""),
            hypotheses=truncate(str(state.get("hypotheses", [])), 1500),
            evidence=truncate(
                str(
                    [
                        {k: e[k] for k in ("id", "source", "excerpt")}
                        for e in state.get("evidence", [])
                    ]
                ),
                6000,
            ),
        )
        rca = await deps.llm_json(prompt, state, key="rca")
        errors = validate_rca(rca, state.get("evidence", []))
        open_questions = [q for q in (rca.get("follow_ups") or []) if q.strip()]
        status = rca.get("status")
        if not errors and status == "conclusive" and open_questions:
            # A question an available tool could answer is work left undone, not a
            # conclusion: loop back to plan with the questions rather than print
            # them as hedges under a confident verdict.
            errors.append(
                "conclusive RCA leaves open questions; answer them with tools "
                f"({len(open_questions)}): {open_questions[:3]}"
            )
            rca["status"] = "inconclusive"
        budget = dict(state["budget"])
        budget["steps"] = state.get("steps", 0)  # a check, not a delta: the reducer adds steps
        exhausted = budget_exhausted(budget)
        return {
            "rca": rca,
            "validation_errors": errors,
            "open_questions": open_questions if errors else [],
            "inconclusive_reason": exhausted,
            "budget": budget,
            "steps": state.get("steps", 0) + 1,
        }

    return validate_findings
