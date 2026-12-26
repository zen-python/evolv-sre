"""Two price sources, a divergence warning, and a dated override that can go stale."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from evolv.eval import pricing
from evolv.eval.harness import Caps
from evolv.eval.runner_live import Refused, make_plan


def test_the_library_rate_is_available_beside_the_override():
    override = pricing.rate_for("gpt-6-luna")
    lib = pricing.library_rate_for("gpt-6-luna")
    assert override is not None and lib is not None
    assert override.source == "operator invoice"
    assert lib.source == "genai-prices"
    assert lib.url == pricing.GENAI_PRICES_URL


def test_a_divergence_over_twenty_percent_is_named(monkeypatch):
    monkeypatch.setitem(pricing.OVERRIDES, "model-x", (0.10, 0.50, "operator invoice"))
    monkeypatch.setattr(
        pricing, "library_rate_for", lambda m: pricing.Rate(0.10, 1.00, "genai-prices")
    )
    warning = pricing.divergence_warning("model-x")
    assert warning and "20%" in warning and "genai-prices" in warning


def test_a_small_divergence_is_not_warned(monkeypatch):
    monkeypatch.setitem(pricing.OVERRIDES, "model-x", (0.10, 0.50, "operator invoice"))
    monkeypatch.setattr(
        pricing, "library_rate_for", lambda m: pricing.Rate(0.10, 0.55, "genai-prices")
    )
    assert pricing.divergence_warning("model-x") == ""


def test_an_override_older_than_ninety_days_is_stale():
    assert pricing.is_stale_override("gpt-6-luna", now=datetime(2027, 1, 1, tzinfo=UTC))
    assert not pricing.is_stale_override("gpt-6-luna", now=datetime(2026, 10, 1, tzinfo=UTC))


def test_the_plan_prints_both_sources_and_refuses_a_stale_override(monkeypatch):
    monkeypatch.setattr("evolv.eval.runner_live.tree_state", lambda repo=None: ("abc", False))
    monkeypatch.setattr(pricing, "is_stale_override", lambda m, now=None, checked=None: True)

    def plan(**kw):
        args = dict(
            context="agent-lab",
            fingerprint="fp",
            scenarios=["02"],
            caps=Caps(run_usd=0.10, session_usd=1.00),
            runs=1,
            model="gpt-6-luna",
        )
        args.update(kw)
        return make_plan(**args)

    with pytest.raises(Refused, match="accept-stale-price"):
        plan()
    line = next(i for i in plan(accept_stale_price=True).lines() if i.startswith("price source"))
    assert "genai-prices" in line and "operator invoice" in line


def test_caps_use_the_higher_rate_when_sources_diverge(monkeypatch):
    monkeypatch.setitem(pricing.OVERRIDES, "model-x", (0.10, 0.50, "operator invoice"))
    monkeypatch.setattr(
        pricing, "library_rate_for", lambda m: pricing.Rate(0.10, 1.00, "genai-prices")
    )
    cap = pricing.cap_rate("model-x")
    assert cap is not None and (cap.input_per_m, cap.output_per_m) == (0.10, 1.00)
    assert "higher rate" in pricing.divergence_warning("model-x")


def test_no_divergence_uses_the_override_rate(monkeypatch):
    monkeypatch.setitem(pricing.OVERRIDES, "model-x", (0.10, 0.50, "operator invoice"))
    monkeypatch.setattr(
        pricing, "library_rate_for", lambda m: pricing.Rate(0.10, 0.55, "genai-prices")
    )
    cap = pricing.cap_rate("model-x")
    assert cap is not None and (cap.input_per_m, cap.output_per_m) == (0.10, 0.50)
