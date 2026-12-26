"""An operator-recorded price check date replaces the invoice date for staleness."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from evolv.eval import pricing
from evolv.eval.harness import Caps
from evolv.eval.runner_live import Refused, make_plan

REAL_STALE = pricing.is_stale_override


def _plan(**kw):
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


@pytest.fixture(autouse=True)
def no_date_staleness(monkeypatch):
    monkeypatch.setattr("evolv.eval.runner_live.tree_state", lambda repo=None: ("abc", False))
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: False)


def test_a_recent_checked_date_supersedes_the_invoice_date():
    assert (
        REAL_STALE("gpt-6-luna", now=datetime(2027, 1, 1, tzinfo=UTC), checked="2026-12-26")
        is False
    )


def test_an_old_checked_date_is_stale():
    assert (
        REAL_STALE("gpt-6-luna", now=datetime(2027, 1, 1, tzinfo=UTC), checked="2026-09-01") is True
    )


def test_the_plan_prints_and_uses_the_checked_date(monkeypatch):
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", REAL_STALE)
    plan = _plan(price_checked="2026-12-26")
    line = next(i for i in plan.lines() if i.startswith("price checked"))
    assert "2026-12-26" in line
    assert plan.price_checked == "2026-12-26"


def test_a_stale_checked_date_is_refused(monkeypatch):
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", REAL_STALE)
    with pytest.raises(Refused, match="checked 2026-01-01"):
        _plan(price_checked="2026-01-01")


def test_storing_a_checked_date_is_explicit(tmp_path):
    from evolv.eval.price_check import store_price_checked

    assert store_price_checked(tmp_path, "2026-12-26") == "2026-12-26"
    assert (tmp_path / "price-checked").read_text().strip() == "2026-12-26"


def test_an_invalid_date_is_refused(tmp_path):
    from evolv.eval.price_check import store_price_checked

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        store_price_checked(tmp_path, "yesterday")
