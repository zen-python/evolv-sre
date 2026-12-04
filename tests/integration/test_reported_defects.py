"""U3, U4 and U6 from the v3.1 defect table.

These are **synthetic**: each one reproduces a defect reported from a live session
from its symptoms, not from a recorded run. When `esre diagnose --record` lands,
the same assertions can run against a captured fixture.

    U3  an RCA cites an evidence id that is not in the ledger
    U4  a sandbox script ran, but tools_used says only the triage snapshot
    U6  a conclusive verdict at 7/12 steps with open questions and a hedged fix
"""

import pytest

from evolv.graph.evidence import validate_rca

pytestmark = pytest.mark.synthetic

RCA = {
    "summary": "hog is OOMKilled",
    "root_cause": {
        "cls": "crash_oom",
        "resource": "deploy/hog",
        "detail": "limit 32Mi",
    },
    "confidence": 0.82,
    "evidence_ids": [],
    "suggested_fix": {"description": "raise the memory limit"},
    "follow_ups": [],
    "status": "conclusive",
}

EVIDENCE = [
    {
        "id": "E1",
        "source": "triage_snapshot",
        "tier": "A0",
        "tool_call_id": "triage",
        "excerpt": "deploy/hog crash_oom OOMKilled limit 32Mi",
        "sha": "aaaa",
    },
    {
        "id": "E2",
        "source": "T1:read_usage",
        "tier": "T1",
        "tool_call_id": "read_usage",
        "excerpt": "deploy/hog peak memory 31Mi at kill",
        "sha": "bbbb",
    },
]


def test_u3_a_citation_must_concern_the_rca_target():
    """A real id cited for a different object is still a wrong citation."""
    rca = {**RCA, "evidence_ids": ["E1"]}
    unrelated = [
        {
            "id": "E1",
            "source": "triage_snapshot",
            "tier": "A0",
            "tool_call_id": "t",
            "excerpt": "deploy/checkout crash_oom OOMkilled",
            "sha": "aaaa",
            "subjects": [
                {"kind": "Deployment", "name": "checkout", "namespace": "default"}
            ],
        }
    ]
    errors = validate_rca(rca, unrelated)
    assert any(
        "subject" in e for e in errors
    ), f"cited evidence is about another object: {errors}"


def test_u4_a_sandbox_run_appears_in_tools_used():
    """The run executed a script; the report must say so, from the audit, not the model."""
    from pathlib import Path

    from evolv.graph.meter import Meter
    from evolv.graph.nodes.report import make_report
    from evolv.security.audit import AuditLog

    class _Deps:
        run_id = "run-u4"
        meter = Meter(run_id="run-u4")

        def __init__(self, tmp: Path) -> None:
            self.audit = AuditLog(tmp / "audit.jsonl")
            # What the broker records when sandboxed code calls it.
            self.audit.write(
                "broker.request", run_id="run-u4", path="/apis/netpol", tool="sandbox"
            )
            self.audit.write(
                "broker.result", run_id="run-u4", path="/apis/netpol", status=200
            )

    import asyncio
    import tempfile

    deps = _Deps(Path(tempfile.mkdtemp()))
    state = {
        "rca": {**RCA, "evidence_ids": ["E1"], "tools_used": ["triage snapshot only"]},
        "evidence": EVIDENCE,
        "budget": {},
        "steps": 7,
    }
    out = asyncio.run(make_report(deps)(state))
    assert out["rca"]["tools_used"] != [
        "triage snapshot only"
    ], "the model's claim survived"
    assert "sandbox" in out["rca"]["tools_used"], out["rca"]["tools_used"]


def _u6_state(steps: int, limit: int) -> dict:
    import time

    return {
        "budget": {
            "steps": 0,
            "steps_limit": limit,
            "tool_calls": 0,
            "tool_calls_limit": 40,
            "tokens": 0,
            "tokens_limit": 150_000,
            "started_at": time.time(),
            "wall_clock_s": 600,
        },
        "steps": steps,
        "evidence": EVIDENCE,
    }


def _u6_rca() -> dict:
    return {
        **RCA,
        "evidence_ids": ["E1"],
        "suggested_fix": {
            "description": "consider raising the limit, usage may be high"
        },
        "open_questions": [
            {
                "kind": "metrics",
                "target": "deploy/hog",
                "question": "what is peak memory usage?",
            }
        ],
    }


async def test_u6_with_budget_the_open_question_routes_back_to_work():
    """Deterministic: 7/12 steps leaves room, so the question becomes a tool call."""
    import tempfile
    from pathlib import Path

    from evolv.graph.builder import route_after_validate
    from evolv.graph.nodes.validate import make_validate
    from tests.conftest import FakeLLM, FakeRuntime

    deps = FakeRuntime(Path(tempfile.mkdtemp()), FakeLLM({"": [_u6_rca()]}))
    out = await make_validate(deps)(_u6_state(steps=7, limit=12))
    # validate_findings decides routing: an answerable question is work, not a verdict.
    assert out["validation_errors"], "an answerable question is not a conclusion"
    assert out["rca"]["answerable_questions"] == 1
    assert route_after_validate(
        {**out, "repair_attempts": 0, "next_calls": [{"tool": "x"}]}
    ) == ("execute_tools")


async def test_u6_without_budget_it_ends_at_a_named_status():
    """Deterministic: no budget to answer, so the status and its reason are named."""
    import tempfile
    from pathlib import Path

    from evolv.graph.nodes.finalize import make_finalize
    from evolv.graph.nodes.validate import make_validate
    from tests.conftest import FakeLLM, FakeRuntime

    deps = FakeRuntime(Path(tempfile.mkdtemp()), FakeLLM({"": [_u6_rca()]}))
    state = await make_validate(deps)(_u6_state(steps=11, limit=12))
    out = await make_finalize(deps)({**_u6_state(steps=11, limit=12), **state})
    assert out["rca"]["status"] == "inconclusive", out["rca"].get("status_reasons")
    reasons = out["rca"]["status_reasons"]
    assert "open_questions_unanswered" in reasons
    assert "no_validated_fix" in reasons
    assert not out.get("next_calls"), "no budget means no loop"


def test_the_actionability_cap_holds_without_operator_steps():
    """No fixture may mask the gate: a bare description cannot conclude."""
    from evolv.graph.fix import resolve_status

    rca = {
        "status": "conclusive",
        "root_cause": {"cls": "crash_oom", "resource": "deploy/hog"},
        "evidence_ids": ["E1"],
        "suggested_fix": {"description": "raise the memory limit"},
    }
    status, reasons = resolve_status(rca, EVIDENCE, {}, None)
    assert status == "likely" and "no_validated_fix" in reasons
