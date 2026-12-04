"""--ci answers 'is the workload healthy', which is not 'did the agent finish'."""

import pytest

from evolv.cli import EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_OK, ci_verdict


def _rca(cls: str | None, status: str = "conclusive") -> dict:
    return {"status": status, "root_cause": {"cls": cls} if cls else {}}


def test_a_confident_diagnosis_of_a_broken_workload_fails_the_gate():
    assert ci_verdict(_rca("image_pull")) == ("fault", EXIT_FAIL)


def test_a_healthy_verdict_passes():
    assert ci_verdict(_rca("healthy")) == ("healthy", EXIT_OK)


def test_inconclusive_fails_closed_by_default():
    assert ci_verdict(_rca(None, "inconclusive")) == ("inconclusive", EXIT_INCONCLUSIVE)


def test_inconclusive_can_be_allowed_explicitly():
    assert ci_verdict(_rca(None, "inconclusive"), allow_inconclusive=True) == (
        "inconclusive",
        EXIT_OK,
    )


@pytest.mark.parametrize("cls", ["crash_oom", "network_policy", "probe", "quota"])
def test_every_failure_class_is_a_fault(cls):
    assert ci_verdict(_rca(cls))[0] == "fault"
