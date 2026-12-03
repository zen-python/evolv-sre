"""Fix proposals and the actionability gate.

Spec v3.1 §5.2 and §6.2. A `conclusive` verdict means "I can tell you what to change
and how to check it". Until UX-2 builds real patches, the only thing that can carry
that weight is an `operator_action`: a change the agent cannot express as a patch
(add node capacity, ask another team to rotate a credential) with the steps to take.

UX-2 fills in `kind="patch"` with a live-read target and a code-generated diff; this
gate does not change when it does, because it asks the proposal to validate itself.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ObjRef(BaseModel):
    kind: str
    name: str
    namespace: str = ""
    uid: str = ""
    resource_version: str = ""


class FixProposal(BaseModel):
    """What UX-2 will produce. `validate_proposal` decides whether it may conclude."""

    kind: Literal["patch", "new_object", "operator_action"]
    target: ObjRef | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    patch_type: Literal["json_patch", "strategic_merge"] | None = None
    patch: Any = None
    new_manifest: dict | None = None
    operator_steps: list[str] = Field(default_factory=list)
    derivation: str = ""
    risk: Literal["low", "medium", "high"] = "medium"
    verify: list[str] = Field(default_factory=list)
    rollback: list[str] = Field(default_factory=list)
    managed_by: str | None = None


def _action_from_rca(rca: dict) -> FixProposal | None:
    """The structured proposal, when the model gave one, or an operator action."""
    raw = rca.get("fix") or rca.get("fix_proposal")
    if isinstance(raw, dict):
        try:
            return FixProposal(**raw)
        except ValueError:
            return None
    fix = rca.get("suggested_fix") or {}
    steps = fix.get("operator_steps") or []
    if steps and all(isinstance(s, str) and s.strip() for s in steps):
        return FixProposal(
            kind="operator_action",
            operator_steps=steps,
            derivation=fix.get("description", ""),
            evidence_ids=list(rca.get("evidence_ids") or []),
            verify=fix.get("verification_steps") or [],
            rollback=fix.get("rollback_note") or [],
        )
    return None


def validate_proposal(proposal: FixProposal | None, evidence_ids: set[str]) -> list[str]:
    """Reasons a proposal cannot carry a conclusive verdict. Empty means it can."""
    if proposal is None:
        return ["no actionable fix: conclusive needs a proposal or operator_action"]
    errors: list[str] = []
    if proposal.kind == "operator_action":
        if not proposal.operator_steps:
            errors.append("operator_action needs at least one step")
        if any(not s.strip() for s in proposal.operator_steps):
            errors.append("operator_action steps must not be blank")
    elif proposal.kind == "patch":
        if proposal.target is None:
            errors.append("a patch needs a target read from the live object")
        elif not proposal.target.resource_version:
            errors.append("a patch target must carry the live resourceVersion")
        if proposal.patch_type is None or proposal.patch in (None, [], {}):
            errors.append("a patch needs a patch_type and a patch")
    elif proposal.kind == "new_object" and not proposal.new_manifest:
        errors.append("new_object needs a manifest")
    if not proposal.derivation.strip():
        errors.append("a proposal needs a derivation: how the change was chosen")
    unknown = [i for i in proposal.evidence_ids if i not in evidence_ids]
    if unknown:
        errors.append(f"proposal cites unknown evidence ids: {unknown}")
    if proposal.kind == "patch" and not proposal.verify:
        errors.append("a patch needs verification commands")
    return errors


def cap_status(rca: dict, evidence: list[dict]) -> dict:
    """Apply the actionability rule in place and return the RCA.

    A proposal that validates keeps `conclusive`; anything else is `likely`, which is
    what "I know what is wrong but cannot show you the edit" honestly is.
    """
    status = rca.get("status", "conclusive")
    if status != "conclusive":
        return rca
    ids = {e["id"] for e in evidence}
    errors = validate_proposal(_action_from_rca(rca), ids)
    rca["actionable"] = not errors
    if errors:
        rca["status"] = "likely"
        rca["actionability_errors"] = errors
    return rca
