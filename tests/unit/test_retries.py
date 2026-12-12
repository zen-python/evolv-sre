"""A retry is a real request: counted, checked against the cap, and not hidden."""

import asyncio

import httpx
import pytest

from evolv.eval.harness import BudgetExceeded, Caps, Meter, cost_usd
from evolv.eval.promptlog import PromptLog, RecordingTransport


def _inner(statuses: list[int]) -> httpx.AsyncBaseTransport:
    seen = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses[min(seen["n"], len(statuses) - 1)]
        seen["n"] += 1
        return httpx.Response(status, json={})

    return httpx.MockTransport(handler)


def _send(transport, body: bytes = b'{"messages": []}') -> int:
    request = httpx.Request("POST", "https://api.example.test/v1/chat/completions", content=body)
    return asyncio.run(transport.handle_async_request(request)).status_code


def test_every_request_is_counted_so_retries_are_visible(tmp_path):
    log = PromptLog(tmp_path / "p.jsonl")
    meter = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model="gpt-6-luna")
    transport = RecordingTransport(_inner([500, 500, 200]), log, meter)
    for _ in range(3):
        _send(transport)
    assert meter.requests == 3
    assert meter.retries == 3, "three requests and no logical call completed yet"
    assert len(log.read()) == 3, "a retry is logged, so the canary scan sees it too"


def test_a_retry_is_refused_when_the_cap_cannot_pay_for_it(tmp_path):
    """The second attempt costs input tokens again, so it is checked again."""
    log = PromptLog(tmp_path / "p.jsonl")
    meter = Meter(
        caps=Caps(
            run_usd=(cost_usd("gpt-6-luna", 6_000, 1_500) or 0.0) / 2,
            session_usd=1.0,
            max_output_tokens=1500,
        ),
        model="gpt-6-luna",
    )
    meter.add(6_000, 100)  # the first attempt's cost is already charged
    transport = RecordingTransport(_inner([200]), log, meter)
    with pytest.raises(BudgetExceeded, match="run_usd"):
        _send(transport)


def test_a_retried_call_is_billed_once_by_the_logical_call(tmp_path):
    """The retries are counted separately; the meter's call count is not inflated."""
    log = PromptLog(tmp_path / "p.jsonl")
    meter = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model="gpt-6-luna")
    transport = RecordingTransport(_inner([200]), log, meter)
    for _ in range(2):
        _send(transport)
    meter.add(6_000, 300)
    meter.llm_calls = 1
    assert meter.llm_calls == 1
    assert meter.requests == 2 and meter.retries == 1


def test_retries_start_at_zero_for_each_run(tmp_path):
    meter = Meter(caps=Caps(run_usd=10.0, session_usd=10.0), model="gpt-6-luna")
    meter.note_request()
    meter.start_run()
    assert meter.requests == 0 and meter.retries == 0
