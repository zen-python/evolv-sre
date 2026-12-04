"""execute_tools: parallel T0/T1 calls, redacted and recorded as evidence."""

from __future__ import annotations

import asyncio
from typing import Any

from evolv.config import settings
from evolv.graph.evidence import call_key, evidence_id, is_repeat, truncate
from evolv.graph.state import AgentState, budget_exhausted
from evolv.graph.subjects import from_result

SEMAPHORE = 4


def make_execute(deps: Any):
    async def execute_tools(state: AgentState) -> dict:
        calls = state.get("next_calls") or []
        seen = list(state.get("seen_calls") or [])
        evidence: list[dict] = []
        notes: list[str] = []
        used = 0
        sem = asyncio.Semaphore(SEMAPHORE)
        limit = settings().max_tool_output_per_turn
        chars = 0

        async def one(call: dict) -> dict | None:
            nonlocal chars
            tool, args = call.get("tool", ""), call.get("args") or {}
            if is_repeat(seen, tool, args):
                notes.append(
                    f"blocked repeat call {tool} {args}; vary the arguments or read "
                    "a different resource"
                )
                return None
            seen.append(call_key(tool, args))
            async with sem:
                try:
                    result = await deps.call_tool(call.get("tier", "T0"), tool, args)
                except Exception as exc:
                    result = {"error": str(exc)}
            text = truncate(str(result), settings().max_evidence_excerpt)
            chars += len(text)
            if chars > limit:
                text = truncate(text, 500)
            tier = call.get("tier", "T0")
            return {
                "id": "",  # numbered after the gather, so ids follow call order
                "source": f"{tier}:{tool}",
                "tier": tier,
                "tool_call_id": call_key(tool, args),
                "excerpt": text,
                "sha": evidence_id(f"{tool}:{args}", result),
                "subjects": from_result(result),
            }

        results = await asyncio.gather(*(one(c) for c in calls))
        ledger = list(state.get("evidence") or [])
        evidence = []
        for r in (r for r in results if r):
            r["id"] = f"E{len(ledger) + len(evidence) + 1}"
            evidence.append(r)
        used = len(calls)
        budget = dict(state["budget"])
        budget["tool_calls"] += used
        budget["steps"] = (
            0  # steps add through their own reducer; this is a check value
        )
        budget["steps"] = state.get("steps", 0)  # for the check only
        exhausted = budget_exhausted(budget)
        budget["steps"] = 0  # and never into the delta
        return {
            "evidence": evidence,
            "seen_calls": seen,
            "budget": budget,
            "tool_output_chars": state.get("tool_output_chars", 0) + chars,
            "inconclusive_reason": exhausted,
            "notes": state.get("notes", []) + notes,
        }

    return execute_tools
