"""The session totals must equal the sum of the per-call rows, always."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from evolv.eval.harness import Caps, Meter

# The two calls scenario 01 actually made: (input, output).
INTAKE = (3_820, 722)
PLAN = (3_406, 8_192)
CALLS = [("intake", INTAKE), ("triage_and_plan", PLAN)]


def response(inp: int, out: int) -> SimpleNamespace:
    return SimpleNamespace(
        content="{}",
        usage_metadata={"input_tokens": inp, "output_tokens": out},
        response_metadata={},
    )


def call(meter: Meter, node: str, inp: int, out: int) -> None:
    """Exactly what Runtime.llm_json does: snapshot, call, snapshot, record the delta."""
    before = meter.snapshot()
    meter.llm([], response(inp, out))
    after = meter.snapshot()
    meter.record_call(
        node,
        after["prompt_tokens"] - before["prompt_tokens"],
        after["completion_tokens"] - before["completion_tokens"],
    )


def test_session_totals_equal_the_sum_of_the_per_call_rows():
    meter = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model="gpt-6-luna")
    meter.start_run()
    for node, (inp, out) in CALLS:
        call(meter, node, inp, out)

    per_call_tokens = sum(c["prompt_tokens"] + c["completion_tokens"] for c in meter.calls)
    per_call_usd = sum(c["usd"] for c in meter.calls)
    per_call_reasoning = sum(c["reasoning_tokens"] for c in meter.calls)
    assert meter.tokens == per_call_tokens
    assert meter.reasoning_tokens == per_call_reasoning
    assert meter.session_usd == round(per_call_usd, 9)
    # The bound that refuses a call and the overshoot that names one read the same total.
    assert meter.caps.run_usd > meter.session_usd
    assert meter.overshoot() == "", meter.overshoot()


def test_a_record_whose_totals_disagree_with_its_rows_fails_the_checklist():
    from evolv.eval.smoke import checklist, passed

    def checks(mismatch: str):
        return checklist(
            record={"scenario": "01"},
            prompt_log=["x"],
            canary_problems=[],
            canaries=None,
            namespace_gone=True,
            spent_usd=0.0,
            cap_usd=1.0,
            dry_run=None,
            totals_mismatch=mismatch,
        )

    ok = next(c for c in checks("") if "per-call rows" in c.name)
    assert ok.state == "ok"
    bad = next(c for c in checks("tokens 8070 != rows 16140") if "per-call rows" in c.name)
    assert bad.state == "fail" and "16140" in bad.detail
    assert not passed(checks("tokens 8070 != rows 16140"))


def test_the_overshoot_check_reads_the_summed_total():
    """A cap just under the summed spend must report the summed spend, not half of it."""
    from evolv.eval.harness import BudgetExceeded

    meter = Meter(caps=Caps(run_usd=0.001, session_usd=10.0), model="gpt-6-luna")
    meter.start_run()
    with pytest.raises(BudgetExceeded) as caught:
        for node, (inp, out) in CALLS:
            call(meter, node, inp, out)
    # The refusal names the spend it summed, which is the same number the rows show.
    assert caught.value.spent == pytest.approx(meter.run_usd, abs=1e-9)
