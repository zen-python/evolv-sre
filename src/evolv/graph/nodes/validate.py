"""validate_findings: deterministic gate between the model and the report."""

from __future__ import annotations

from typing import Any

from evolv.graph import confidence as confidence_mod
from evolv.graph import fix as fix_mod
from evolv.graph import questions as questions_mod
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
        evidence = state.get("evidence", [])
        errors = validate_rca(rca, evidence)
        # Structured questions only: a kind we can map to a tool, or it is dropped.
        calls, dropped = questions_mod.to_calls(rca.get("open_questions") or [], evidence)
        open_questions = [q.get("question") for q in rca.get("open_questions") or [] if q]
        rca["dropped_questions"] = dropped
        status = rca.get("status")
        if not errors and status == "conclusive" and calls and questions_mod.may_loop(state):
            # Work an available tool can still do is not a conclusion.
            errors.append(
                "conclusive RCA leaves answerable open questions; answer them with tools "
                f"({len(calls)})"
            )
            rca["status"] = "inconclusive"
        elif not errors and status == "conclusive" and calls:
            # Out of budget to answer them: say so, and keep the questions.
            rca["status"] = "inconclusive"
            rca["open_questions"] = open_questions
            errors.append("open questions unanswered: budget reserved for the report")
        # Actionability: conclusive needs a validated proposal or operator action.
        if not errors:
            fix_mod.cap_status(rca, evidence)
        # Computed confidence replaces whatever number the model stated.
        rca["confidence"] = confidence_mod.assess(rca, evidence)["level"]
        rca["confidence_detail"] = confidence_mod.assess(rca, evidence)
        budget = dict(state["budget"])
        budget["steps"] = state.get("steps", 0)  # a check, not a delta: the reducer adds steps
        exhausted = budget_exhausted(budget)
        return {
            "rca": rca,
            "validation_errors": errors,
            "open_questions": open_questions if errors else [],
            "next_calls": calls if errors and questions_mod.may_loop(state) else [],
            **(questions_mod.record_loop(state) if errors and calls else {}),
            "inconclusive_reason": exhausted,
            "budget": budget,
            "steps": state.get("steps", 0) + 1,
        }

    return validate_findings
