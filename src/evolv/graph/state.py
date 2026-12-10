"""Graph state. Only redacted data enters it."""

from __future__ import annotations

import time
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field, ValidationInfo, field_validator


def add_evidence(left: list, right: list) -> list:
    """Append-only reducer; ids are unique so parallel branches never collide."""
    seen = {e["id"] for e in left}
    return left + [e for e in right if e["id"] not in seen]


def add_scripts(left: list, right: list) -> list:
    return left + right


def add_count(left: int, right: int) -> int:
    return (left or 0) + (right or 0)


def merge_budget(left: dict | None, right: dict | None) -> dict:
    """Budgets are updated by many nodes; merges must add, never overwrite.

    Several nodes each commit a budget delta against the snapshot they started from
    (a tool call, a plan step, a model round trip). With last-write-wins most of
    those are silently dropped, so the counters under-report exactly when a run is
    busy. Metered fields add; limits and the start time are carried forward.
    """
    out = dict(left or {})
    for key, value in (right or {}).items():
        if key in METERED:
            out[key] = (out.get(key) or 0) + (value or 0)
        else:
            out[key] = value
    return out


METERED = ("steps", "tool_calls", "tokens", "llm_calls", "sandbox_runs")


class Evidence(TypedDict):
    id: str
    source: str
    tool_call_id: str
    excerpt: str
    sha: str
    tier: str
    subjects: list[dict]


class Hypothesis(BaseModel):
    statement: str
    falsifying_check: str
    status: Literal["open", "supported", "refuted"] = "open"


class RootCause(BaseModel):
    cls: str = Field(description="failure class, e.g. image_pull, crash_oom, scheduling")
    resource: str
    detail: str


class SuggestedFix(BaseModel):
    description: str
    patch_diff: str = ""
    dry_run_command: str = ""


class RCA(BaseModel):
    summary: str
    root_cause: RootCause
    legacy_confidence: bool = False
    confidence: Literal["high", "medium", "low"] = Field(
        default="low", description="computed level, never a model-stated number"
    )

    @field_validator("confidence", mode="before")
    @classmethod
    def _legacy_float_confidence(cls, value: Any, info: ValidationInfo) -> Any:
        """Deprecated: checkpoints written before v3.1.1 stored a number.

        The read path maps it to the level the checklist would have produced and
        logs once; nothing writes a float any more, so this can be removed after
        the v3.2 migration.
        """
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # A model-stated number is never shown as High: it was never calibrated,
            # so the read path caps it at medium and marks the RCA for recomputation.
            _warn_legacy_confidence()
            if info.data is not None:
                info.data["legacy_confidence"] = True
            return "medium" if value >= 0.4 else "low"
        return value

    evidence_ids: list[str]
    ruled_out: list[str] = Field(default_factory=list)
    blast_radius: str = ""
    suggested_fix: SuggestedFix
    verification_steps: list[str] = Field(default_factory=list)
    rollback_note: str = ""
    follow_ups: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    cost: dict[str, Any] = Field(default_factory=dict)
    status: Literal["conclusive", "inconclusive"] = "conclusive"


class Budget(TypedDict):
    steps: int
    steps_limit: int
    tool_calls: int
    tool_calls_limit: int
    tokens: int
    tokens_limit: int
    started_at: float
    wall_clock_s: int
    llm_calls: int
    sandbox_runs: int
    tokens_estimated: bool


def new_budget(
    max_steps: int = 12,
    max_tool_calls: int = 40,
    max_tokens: int = 150_000,
    wall_clock_s: int = 600,
) -> Budget:
    return Budget(
        steps=0,
        steps_limit=max_steps,
        tool_calls=0,
        tool_calls_limit=max_tool_calls,
        tokens=0,
        tokens_limit=max_tokens,
        started_at=time.time(),
        wall_clock_s=wall_clock_s,
    )


def budget_exhausted(b: Budget) -> str | None:
    if b.get("steps", 0) >= b.get("steps_limit", 12):
        return "steps"
    if b.get("tool_calls", 0) >= b.get("tool_calls_limit", 40):
        return "tool_calls"
    if b.get("tokens", 0) >= b.get("tokens_limit", 150_000):
        return "tokens"
    if time.time() - b.get("started_at", time.time()) >= b.get("wall_clock_s", 600):
        return "wall_clock"
    return None


class AgentState(TypedDict, total=False):
    cluster_fp: str
    context: str
    tier: str
    symptom: str
    namespace: str
    target: str
    hypotheses: list[dict]
    evidence: Annotated[list[Evidence], add_evidence]
    ephemeral_scripts: Annotated[list[dict], add_scripts]
    public_scripts: Annotated[list[dict], add_scripts]
    steps: Annotated[int, add_count]
    tool_catalog: list[dict]
    retrieved_runbooks: list[dict]
    proposed_tool: dict | None
    promotion_gates: dict | None
    review_decision: dict | None
    rca: dict | None
    fix: dict | None
    fix_errors: list[str]
    fix_rejections: list[str]
    fix_retries: int
    budget: Annotated[Budget, merge_budget]
    repair_attempts: int
    validation_errors: list[str]
    triage: dict | None
    signature: str
    next_calls: list[dict]
    capability_gap: str
    tool_output_chars: int
    seen_calls: list[str]
    inconclusive_reason: str | None
    open_questions: list[str]
    unanswerable: str
    notes: list[str]


_warned_legacy_confidence = False


def _warn_legacy_confidence() -> None:
    import warnings

    # Warned per call, not once per process: the deprecation is about the data being
    # read, and a global latch would hide it from every test but the first.
    warnings.warn(
        "RCA.confidence as a float is deprecated; confidence is computed as "
        "high | medium | low since v3.1.1",
        DeprecationWarning,
        stacklevel=3,
    )
