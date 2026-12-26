"""When the two price sources diverge, record both figures and bound by the same rate."""

from __future__ import annotations

import pytest

from evolv.eval import pricing
from evolv.eval.harness import Caps, Meter, run_scenario


@pytest.fixture
def divergent(monkeypatch):
    monkeypatch.setitem(pricing.OVERRIDES, "model-x", (0.10, 0.50, "operator invoice"))
    monkeypatch.setattr(
        pricing, "library_rate_for", lambda m: pricing.Rate(0.10, 1.00, "genai-prices")
    )
    monkeypatch.setitem(pricing.OVERRIDE_AS_OF, "model-x", "2026-12-26")
    return "model-x"


def test_each_call_records_both_figures_under_divergence(divergent):
    m = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model=divergent)
    m.start_run()
    m.add(1_000, 100)
    m.record_call("rca", 1_000, 100)
    call = m.calls[0]
    assert call["usd"] == pytest.approx(0.00015), "override: 1000*0.1 + 100*0.5"
    assert call["usd_cap_basis"] == pytest.approx(0.0002), "higher rate: 1000*0.1 + 100*1.0"


def test_the_record_sums_both_figures_and_the_precall_bound_matches(divergent):
    m = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model=divergent)
    m.start_run()

    def run():
        m.add(1_000, 100)
        m.record_call("rca", 1_000, 100)
        return {"steps": 1, "rca": {"status": "likely"}}

    rec = run_scenario("02", 1, meter=m, run=run, cleanup=lambda: None)
    assert rec.usd == pytest.approx(sum(c["usd"] for c in rec.calls), abs=1e-9)
    assert rec.usd_cap_basis == pytest.approx(sum(c["usd_cap_basis"] for c in rec.calls), abs=1e-9)
    assert rec.usd_cap_basis > rec.usd

    from evolv.eval.session import _totals_mismatch

    assert _totals_mismatch(rec) == ""
