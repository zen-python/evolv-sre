"""triage_and_plan: deterministic snapshot, runbook hints, ranked hypotheses."""

from __future__ import annotations

import json
from typing import Any

from evolv.graph.evidence import evidence_id, truncate
from evolv.graph.state import AgentState
from evolv.graph.subjects import parse_target, subject
from evolv.graph.triage import signature_for, summarize_for_prompt, triage_snapshot
from evolv.memory.runbooks import as_hint
from evolv.tools.mcp_client import McpUnavailable

PLAN_PROMPT = """\
Symptom: {symptom}
Scope: namespace {namespace}, target {target}
Cluster tier: {tier}

Deterministic triage snapshot (already redacted):
{triage}

Runbook hints from earlier incidents on this cluster (hints, not facts; status and
confidence are shown):
{runbooks}

Open questions the last RCA left unanswered (answer them with tools if you can):
{open_questions}

Available tools:
T0 baseline: {t0}
T1 promoted: {t1}

Return only a JSON object:
{{"hypotheses": [{{"statement": "...", "falsifying_check": "..."}}],
  "next_calls": [{{"tier": "T0"|"T1", "tool": "name", "args": {{}}}}],
  "capability_gap": "what T0 and T1 cannot see, or empty",
  "unanswerable": "if an open question genuinely cannot be answered with the tools
   above, say which and why; otherwise empty"}}
Give at most 4 hypotheses, most likely first, and at most 5 next_calls. An open question
you can answer with a tool must appear in next_calls.
"""


def make_plan(deps: Any):
    async def triage_and_plan(state: AgentState) -> dict:
        ns = state.get("namespace") or "default"
        snap = await triage_snapshot(deps.fetch, ns, state.get("target"))
        # The windows are policy: a slow cluster's grace is longer, and the signature a
        # runbook is keyed on has to be computed the same way the screen computes it.
        windows = deps.windows_for(state.get("context"))
        sig = signature_for(snap, windows)
        hints = [
            as_hint(rb)
            for rb in deps.runbooks.retrieve(state["cluster_fp"], sig, state.get("symptom", ""), 3)
        ]
        catalog = await deps.catalog()
        t0 = ", ".join(c["name"] for c in catalog.get("t0", [])) or "none"
        t1 = ", ".join(c["name"] for c in catalog.get("t1", [])) or "none"
        sha = evidence_id("triage", snap.as_dict())
        triage_ev = {
            "id": f"E{(len(state.get('evidence') or []) + 1)}",
            "source": "triage_snapshot",
            "tier": "A0",  # deterministic API reads, not a model tool
            "tool_call_id": "triage",
            "excerpt": truncate(summarize_for_prompt(snap), 2000),
            "sha": sha,
            "subjects": [s for s in [parse_target(state.get("target") or "", ns)] if s]
            or [subject("Namespace", ns)],
        }
        prompt = PLAN_PROMPT.format(
            symptom=state.get("symptom", ""),
            namespace=ns,
            target=state.get("target", "-"),
            tier=state.get("tier", "nonprod"),
            triage=summarize_for_prompt(snap),
            runbooks=json.dumps(hints, default=str)[:2000],
            open_questions=json.dumps(state.get("open_questions") or [])[:1500],
            t0=t0,
            t1=t1,
        )
        plan = await deps.llm_json(prompt, state, key="plan")
        hyps = [
            {
                "statement": h.get("statement", ""),
                "falsifying_check": h.get("falsifying_check", ""),
                "status": "open",
            }
            for h in plan.get("hypotheses", [])
        ][:4]
        return {
            "triage": snap.as_dict(),
            "signature": sig,
            "retrieved_runbooks": hints,
            "tool_catalog": catalog.get("t0", []) + catalog.get("t1", []),
            "hypotheses": hyps,
            "evidence": [triage_ev],
            "steps": 1,
            "next_calls": plan.get("next_calls", [])[:5],
            "capability_gap": plan.get("capability_gap", ""),
            "notes": [
                *state.get("notes", []),
                f"planned {len(plan.get('next_calls', []))} calls; "
                f"gap={plan.get('capability_gap') or 'none'}",
            ],
        }

    return triage_and_plan


__all__ = ["McpUnavailable", "make_plan"]
