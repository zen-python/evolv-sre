"""commit_promoted_tool: re-validate, fixture test, write, git commit, reload."""

from __future__ import annotations

from typing import Any

from evolv.graph.state import AgentState
from evolv.security.ast_lint import lint_script
from evolv.tools.manifest import Param, new_manifest
from evolv.tools.promote import commit_tool, provenance


def make_commit(deps: Any):
    async def commit_promoted_tool(state: AgentState) -> dict:
        raw = dict(state["proposed_tool"] or {})
        decision = state.get("review_decision") or {}
        if decision.get("code"):
            raw["script"] = decision["code"]
        lint = lint_script(raw.get("script", ""))
        if not lint.ok:
            return {
                "validation_errors": list(lint.errors),
                "notes": [*state.get("notes", []), "promotion refused: lint failed"],
            }
        params = {
            k: Param(**v) if isinstance(v, dict) else v
            for k, v in raw.get("params", {}).items()
        }
        manifest = new_manifest(
            name=raw["name"],
            description=raw.get("description", ""),
            script=raw["script"],
            params=params,
            api_calls=raw.get("api_calls", []),
            provenance=provenance(
                raw.get("incident", ""),
                state["cluster_fp"],
                decision.get("approver") or deps.approver,
                deps.model,
            ),
        )
        path = commit_tool(
            deps.registry, manifest, raw["script"], deps.approver, deps.audit
        )
        deps.broker.register_tool(manifest.name, manifest.api_calls)
        return {
            "notes": [*state.get("notes", []), f"promoted {manifest.name} at {path}"],
            "steps": 1,
        }

    return commit_promoted_tool
