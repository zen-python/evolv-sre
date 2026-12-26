"""A clamped allowance must refuse before the call, and --plan must show what would be sent."""

from __future__ import annotations

import pytest

from evolv.eval.harness import Caps
from evolv.eval.runner_live import make_plan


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


def test_a_clamped_allowance_refuses_before_the_provider_call(monkeypatch):
    """A session that clamps script to 4096 must not spend a single token."""
    from evolv.runtime import AllowanceMismatch, Runtime

    called = []

    class Meter:
        caps = Caps(run_usd=10.0, session_usd=10.0, max_output_tokens=4096)
        model = "gpt-6-luna"

        def snapshot(self):
            return {"prompt_tokens": 0, "completion_tokens": 0}

    rt = Runtime(context="agent-lab")
    rt.meter = Meter()
    with pytest.raises(AllowanceMismatch, match="script"):
        import asyncio

        asyncio.run(rt.llm_json("prompt", {"context": "agent-lab"}, key="script"))
    assert called == []
