"""A clamped allowance must refuse before the call, and --plan must show what would be sent."""

from __future__ import annotations

import pytest

from evolv.eval.harness import Caps
from evolv.eval.runner_live import make_plan


@pytest.fixture(autouse=True)
def accept_override_date(monkeypatch):
    """These tests are about plan shape, not the 90-day price check."""
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: False)


def test_the_plan_prints_the_effective_per_kind_allowances(monkeypatch):
    monkeypatch.setattr("evolv.eval.runner_live.tree_state", lambda repo=None: ("abc1234", False))
    plan = make_plan(
        context="agent-lab",
        fingerprint="fp",
        scenarios=["02"],
        caps=Caps(run_usd=0.10, session_usd=1.00, allowance_profile="plan-intake-headroom"),
        runs=1,
        model="gpt-6-luna",
    )
    line = next(item for item in plan.lines() if item.startswith("allowances"))
    assert "plan=4096" in line and "intake=2048" in line and "rca=8192" in line
    assert "script=12000" in line


def test_a_client_with_a_stale_allowance_refuses_before_the_provider_call():
    """A cached client with another allowance must not spend a single token."""
    import asyncio
    from types import SimpleNamespace

    from evolv.runtime import AllowanceMismatch, Runtime

    called = []

    class Meter:
        caps = Caps(run_usd=10.0, session_usd=10.0)
        model = "gpt-6-luna"

        def snapshot(self):
            return {"prompt_tokens": 0, "completion_tokens": 0}

    rt = Runtime(context="agent-lab")
    rt.meter = Meter()
    # A client left over from a different profile: 4096 instead of script's 12000.
    rt._llms["script"] = SimpleNamespace(max_tokens=4096, ainvoke=lambda m: called.append(m))
    with pytest.raises(
        AllowanceMismatch, match="script: client would send 4096, effective allowance is 12000"
    ):
        asyncio.run(rt.llm_json("prompt", {"context": "agent-lab"}, key="script"))
    assert called == []
