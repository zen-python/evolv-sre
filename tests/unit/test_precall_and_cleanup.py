from __future__ import annotations

import pytest

from evolv.eval import wire
from evolv.eval.harness import BudgetExceeded, Caps, Meter


def _meter(**caps) -> Meter:
    """A meter on a priced model, so the money checks are real.

    A local endpoint is free and would make every money assertion vacuous.
    """
    return Meter(caps=Caps(**caps), model="gpt-6-luna")


def test_a_call_is_refused_before_it_when_its_worst_case_exceeds_the_run_cap() -> None:
    """Smoke A spent $0.0878 against a $0.05 cap because nothing bounded the completion."""
    meter = _meter(run_usd=0.05, session_usd=1.0, max_output_tokens=4096)
    with pytest.raises(BudgetExceeded, match="run_usd spent="):
        meter.check_before_call(prompt_tokens=8_000)
    assert meter.run_usd == 0.0, "refused before anything was spent"


def test_a_call_that_fits_the_cap_is_allowed() -> None:
    meter = _meter(run_usd=0.05, session_usd=1.0, max_output_tokens=1000)
    meter.check_before_call(prompt_tokens=8_000)  # 0.02 in + 0.01 out = 0.03 < 0.05


def test_the_refusal_names_what_it_would_have_spent_and_what_it_was_allowed() -> None:
    meter = _meter(run_usd=0.05, session_usd=1.0, max_output_tokens=4096)
    with pytest.raises(BudgetExceeded) as exc:
        meter.check_before_call(prompt_tokens=8_000)
    assert exc.value.reason == "run_usd"
    assert exc.value.cap == 0.05
    assert exc.value.spent > 0.05, "the projection is the worst case, not the prompt alone"
    assert "spent=" in str(exc.value) and "cap=" in str(exc.value)


def test_the_session_cap_is_checked_as_well_as_the_run_cap() -> None:
    meter = _meter(run_usd=1.0, session_usd=0.05, max_output_tokens=4096)
    with pytest.raises(BudgetExceeded, match="session_usd"):
        meter.check_before_call(prompt_tokens=8_000)


def test_the_token_caps_use_the_same_worst_case() -> None:
    meter = _meter(
        run_tokens=1_000,
        run_usd=10.0,
        session_tokens=10_000,
        session_usd=10.0,
        max_output_tokens=4096,
    )
    with pytest.raises(BudgetExceeded, match="run_tokens"):
        meter.check_before_call(prompt_tokens=500)


def test_a_local_endpoint_is_never_refused_for_money() -> None:
    meter = Meter(
        caps=Caps(run_usd=0.0, session_usd=0.0, max_output_tokens=4096),
        model="llama3.1:8b",
        local=True,
    )
    meter.check_before_call(prompt_tokens=8_000)


def test_dry_run_for_distinguishes_operator_action() -> None:
    out = wire.dry_run_for("agent-chaos-02-x", {"fix": {"kind": "operator_action"}})
    assert out == {"not_applicable": True, "detail": "the proposal is an operator action"}


def test_cleanup_polls_until_namespace_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    states = iter([True, True, False])

    monkeypatch.setattr(
        wire, "cleanup_ns", lambda context, run_id=None, runner=None: calls.append("delete")
    )
    monkeypatch.setattr(wire, "exists", lambda context, ns: next(states, False))

    wire._cleanup("agent-lab", "agent-chaos-02-test", timeout_s=2.0, poll_s=0.0)
    assert calls == ["delete"]


def test_a_post_call_overshoot_is_named_with_its_numbers() -> None:
    meter = _meter(run_usd=0.05, session_usd=1.0, max_output_tokens=4096)
    # What smoke A did: 0.088 spent against 0.05. add() raises, and the numbers travel.
    with pytest.raises(BudgetExceeded) as exc:
        meter.add(8_000, 4_000)
    assert exc.value.reason == "run_usd"
    assert exc.value.spent > 0.05 and exc.value.cap == 0.05
    assert meter.overshoot().startswith("run_usd spent=")


def test_no_overshoot_when_the_call_fits() -> None:
    meter = _meter(run_usd=0.50, session_usd=1.0, max_output_tokens=4096)
    meter.add(8_000, 4_000)
    assert meter.overshoot() == ""
