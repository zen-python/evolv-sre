from __future__ import annotations

import pytest

from evolv.eval import wire
from evolv.eval.harness import BudgetExceeded, Caps, Meter


def test_meter_check_before_call_aborts_at_cap() -> None:
    meter = Meter(caps=Caps(run_tokens=100, run_usd=0.05, session_tokens=100, session_usd=0.10))
    meter.run_tokens = 100
    with pytest.raises(BudgetExceeded, match="run_tokens"):
        meter.check_before_call()


def test_meter_check_before_call_aborts_on_projected_prompt_tokens() -> None:
    meter = Meter(caps=Caps(run_tokens=100, run_usd=0.05, session_tokens=100, session_usd=0.10))
    meter.run_tokens = 60
    with pytest.raises(BudgetExceeded, match="run_tokens"):
        meter.check_before_call(prompt_tokens=50)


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
