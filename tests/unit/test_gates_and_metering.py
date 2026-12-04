"""Counters, tool attribution and the citation gate: what the run did, not what it said."""

import tempfile
from pathlib import Path

from evolv.graph.fix import FixProposal, ObjRef
from evolv.graph.state import merge_budget
from evolv.security.audit import AuditLog


def test_budget_deltas_add_instead_of_overwriting():
    """Two nodes each commit a delta from the same snapshot; neither may be lost."""
    left = {
        "steps": 1,
        "tool_calls": 2,
        "tokens": 100,
        "steps_limit": 12,
        "started_at": 1.0,
    }
    right = {"steps": 1, "tool_calls": 3, "tokens": 50, "steps_limit": 12}
    merged = merge_budget(left, right)
    assert (merged["steps"], merged["tool_calls"], merged["tokens"]) == (2, 5, 150)
    assert merged["started_at"] == 1.0


def test_an_absent_budget_side_is_harmless():
    assert merge_budget(None, {"tool_calls": 1})["tool_calls"] == 1
    assert merge_budget({"tool_calls": 1}, None)["tool_calls"] == 1


def test_tools_come_from_the_audit_log():
    audit = AuditLog(Path(tempfile.mkdtemp()) / "audit.jsonl")
    audit.write("broker.request", run_id="r", path="/api/v1/nodes")
    audit.write("broker.request", run_id="r", path="/np", tool="list_network_policies")
    audit.write("broker.request", run_id="r", path="/np2", tool="list_network_policies")
    audit.write("broker.request", run_id="other", path="/pods")
    assert audit.tools_for("r") == ["list_network_policies", "broker"]
    assert audit.tools_for("nothing") == []


def test_the_sandbox_names_itself_in_the_audit():
    audit = AuditLog(Path(tempfile.mkdtemp()) / "audit.jsonl")
    audit.write("broker.request", run_id="r", path="/pods", tool="sandbox")
    # U4: a script that ran is reported as such, never folded into "broker".
    assert audit.tools_for("r") == ["sandbox"]


async def test_a_conclusive_rca_with_open_questions_is_sent_back_to_work():
    from evolv.graph.nodes.validate import make_validate
    from tests.conftest import FakeLLM, FakeRuntime

    rca = {
        "summary": "hog is OOMKilled",
        "root_cause": {
            "cls": "crash_oom",
            "resource": "deploy/hog",
            "detail": "limit 32Mi",
        },
        "confidence": 0.8,
        "evidence_ids": ["E1"],
        "suggested_fix": {"description": "raise the limit"},
        "open_questions": [
            {
                "kind": "read_object",
                "target": "deploy/hog",
                "question": "what is the Deployment memory limit?",
            },
            {"kind": "metrics", "target": "deploy/hog", "question": "peak usage?"},
        ],
        "status": "conclusive",
    }
    deps = FakeRuntime(Path(tempfile.mkdtemp()), FakeLLM({"": [rca]}))
    state = {
        "budget": {
            "steps": 0,
            "steps_limit": 12,
            "tool_calls": 0,
            "tool_calls_limit": 40,
            "tokens": 0,
            "tokens_limit": 1000,
            "started_at": 0,
            "wall_clock_s": 600,
        },
        "steps": 3,
        "evidence": [
            {
                "id": "E1",
                "source": "t",
                "tool_call_id": "t",
                "excerpt": "deploy/hog crash_oom OOMKilled limit 32Mi",
            }
        ],
    }
    out = await make_validate(deps)(state)
    # validate_findings refuses the conclusion; finalize_status names the status.
    assert out["validation_errors"], "an open question under a confident verdict is not final"
    assert len(out["open_questions"]) == 2
    from evolv.graph.nodes.finalize import make_finalize

    final = await make_finalize(deps)({**state, **out})
    assert final["rca"]["status"] == "inconclusive"


async def test_an_unknown_citation_is_rejected_by_name():
    from evolv.graph.evidence import validate_rca

    errors = validate_rca(
        {
            "summary": "s",
            "root_cause": {
                "cls": "image_pull",
                "resource": "deploy/api",
                "detail": "bad tag",
            },
            "confidence": 0.5,
            "evidence_ids": ["Edeadbeef"],
            "suggested_fix": {"description": "fix tag"},
        },
        [{"id": "E8b32a784", "excerpt": "deploy/api image pull"}],
    )
    assert any("unknown evidence ids" in e and "Edeadbeef" in e for e in errors)


def test_evidence_without_subjects_is_rejected_not_capped():
    """Fail closed: an unscoped citation is an error the model must fix, not a weaker status."""
    from evolv.graph.evidence import validate_rca

    rca = {
        "summary": "hog is OOMKilled",
        "root_cause": {"cls": "crash_oom", "resource": "deploy/hog", "detail": "limit 32Mi"},
        "evidence_ids": ["E1"],
        "suggested_fix": {"description": "raise the limit"},
    }
    unscoped = [{"id": "E1", "excerpt": "deploy/hog crash_oom limit 32Mi"}]
    errors = validate_rca(rca, unscoped)
    assert any("no subject_refs" in e for e in errors), errors

    scoped = [{**unscoped[0], "subjects": [{"kind": "Deployment", "name": "hog"}]}]
    assert validate_rca(rca, scoped) == []


def test_the_unscoped_cap_is_gone_from_resolve_status():
    from evolv.graph.fix import resolve_status

    rca = {
        "status": "conclusive",
        "root_cause": {"cls": "image_pull", "resource": "deploy/hog"},
        "evidence_ids": ["E1"],
    }
    fix = FixProposal(
        kind="operator_action",
        operator_action="rotate_credential",
        cls="image_pull",
        target=ObjRef(kind="Deployment", name="hog"),
        operator_steps=["rotate"],
        derivation="d",
        evidence_ids=["E1"],
    )
    evidence = [{"id": "E1", "excerpt": "x", "subjects": [{"kind": "Deployment", "name": "hog"}]}]
    status, reasons = resolve_status(rca, evidence, {}, fix)
    assert "citation_unscoped" not in reasons
    assert status == "conclusive", reasons
