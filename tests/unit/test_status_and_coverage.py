"""The status rule, structural question coverage, enumerated actions, legacy confidence."""

import pytest

from evolv.graph.fix import FixProposal, ObjRef, resolve_status
from evolv.graph.questions import answered, to_calls

EVIDENCE = [
    {"id": "E1", "source": "A0:triage", "tier": "A0", "tool_call_id": "triage",
     "excerpt": "deploy/hog crash_oom OOMKilled", "sha": "a",
     "subjects": [{"kind": "Deployment", "name": "hog", "namespace": "default"}]},
]
ACTION = FixProposal(
    kind="operator_action",
    operator_action="fix_upstream_source",
    cls="network_policy",
    target=ObjRef(kind="Deployment", name="hog", namespace="default"),
    operator_steps=["add an allow rule"],
    derivation="default-deny selects every pod in the namespace",
    evidence_ids=["E1"],
)
TARGET = {"kind": "Deployment", "name": "hog", "namespace": "default"}


def _rca(**kw) -> dict:
    return {"status": "conclusive", "root_cause": {"cls": "network_policy",
                                                   "resource": "deploy/hog"},
            "evidence_ids": ["E1"], **kw}


@pytest.mark.parametrize(
    "rca, budget, fix, want_status, want_reasons",
    [
        (_rca(), {}, ACTION, "conclusive", []),
        (_rca(), {}, None, "likely", ["no_validated_fix"]),
        (_rca(), {"exhausted": True}, ACTION, "inconclusive", ["budget_exhausted"]),
        (_rca(answerable_questions=1), {"can_loop": True}, ACTION, "likely",
         ["open_questions_answerable"]),
        (_rca(answerable_questions=1), {"can_loop": False}, ACTION, "inconclusive",
         ["open_questions_unanswered"]),
        # every applicable cap is recorded, not just the first
        (_rca(answerable_questions=1), {"can_loop": False}, None, "inconclusive",
         ["open_questions_unanswered", "no_validated_fix"]),
        (_rca(answerable_questions=1, status="inconclusive"), {"exhausted": True}, None,
         "inconclusive", ["budget_exhausted", "open_questions_unanswered", "no_validated_fix"]),
        (_rca(status="nonsense"), {}, ACTION, "inconclusive", ["status_unknown"]),
    ],
)
def test_resolve_status_is_ordered_and_records_every_cap(rca, budget, fix, want_status, want_reasons):
    status, reasons = resolve_status(rca, EVIDENCE, budget, fix)
    assert status == want_status
    assert reasons == want_reasons


def test_a_patch_without_a_live_target_cannot_conclude():
    bad = FixProposal(kind="patch", patch_type="json_patch", patch=[{"op": "replace"}],
                      derivation="d", evidence_ids=["E1"], verify=["kubectl get"])
    status, reasons = resolve_status(_rca(), EVIDENCE, {}, bad)
    assert status == "likely" and "proposal_invalid" in reasons


def test_an_unenumerated_operator_action_is_rejected():
    vague = FixProposal(kind="operator_action", operator_action="investigate further",
                        cls="network_policy", target=ObjRef(kind="Deployment", name="hog"),
                        operator_steps=["investigate further"], derivation="?", evidence_ids=["E1"])
    status, reasons = resolve_status(_rca(), EVIDENCE, {}, vague)
    assert status == "likely" and "proposal_invalid" in reasons


def test_an_action_must_fit_the_failure_class():
    wrong = ACTION.model_copy(update={"operator_action": "remove_finalizer"})
    status, _ = resolve_status(_rca(), EVIDENCE, {}, wrong)
    assert status == "likely", "remove_finalizer cannot fix a network_policy"


def test_an_action_needs_evidence_and_a_target():
    bare = ACTION.model_copy(update={"evidence_ids": [], "target": None})
    status, reasons = resolve_status(_rca(), EVIDENCE, {}, bare)
    assert status == "likely" and "proposal_invalid" in reasons


# ---- structural question coverage -----------------------------------------


def test_triage_answers_a_status_question_about_the_same_target():
    q = {"kind": "read_object", "target": "deploy/hog"}
    assert answered(q, EVIDENCE), "A0 triage covers read_object and names deploy/hog"


def test_triage_does_not_answer_a_metrics_question():
    q = {"kind": "metrics", "target": "deploy/hog"}
    assert not answered(q, EVIDENCE), "triage never reports usage"


def test_a_question_about_another_object_is_not_answered():
    q = {"kind": "read_object", "target": "deploy/checkout"}
    assert not answered(q, EVIDENCE)


def test_an_unknown_source_covers_nothing():
    unknown = [{**EVIDENCE[0], "source": "T9:mystery"}]
    assert not answered({"kind": "read_object", "target": "deploy/hog"}, unknown)


def test_a_question_is_dropped_when_its_kind_has_no_tool():
    calls, dropped = to_calls([{"kind": "gossip", "target": "deploy/hog"}], [])
    assert calls == [] and len(dropped) == 1


def test_answered_questions_are_not_sent_back_to_a_tool():
    calls, _ = to_calls([{"kind": "read_object", "target": "deploy/hog"}], EVIDENCE)
    assert calls == []


# ---- legacy confidence -----------------------------------------------------


@pytest.mark.parametrize("value, level", [(0.2, "low"), (0.6, "medium"), (0.9, "high")])
def test_a_legacy_float_confidence_loads_as_a_level(value, level):
    from evolv.graph.state import RCA

    with pytest.warns(DeprecationWarning):
        rca = RCA(summary="s", root_cause={"cls": "network_policy", "resource": "deploy/hog", "detail": "d"},
                  confidence=value, evidence_ids=["E1"],
                  suggested_fix={"description": "x"})
    assert rca.confidence == level


def test_a_level_is_accepted_unchanged():
    from evolv.graph.state import RCA

    rca = RCA(summary="s", root_cause={"cls": "network_policy", "resource": "deploy/hog", "detail": "d"},
              confidence="high", evidence_ids=["E1"], suggested_fix={"description": "x"})
    assert rca.confidence == "high"


def test_a_nonsense_confidence_is_rejected():
    from pydantic import ValidationError

    from evolv.graph.state import RCA

    with pytest.raises(ValidationError):
        RCA(summary="s", root_cause={"cls": "network_policy", "resource": "deploy/hog", "detail": "d"},
            confidence="very sure", evidence_ids=[], suggested_fix={"description": "x"})
