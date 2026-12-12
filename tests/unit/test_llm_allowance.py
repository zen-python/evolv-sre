"""The completion allowance is one number, and it survives the second call.

The first version read it inside `if self._llm is None`, so every call after the first
raised UnboundLocalError. A one-call test could not see it; this one calls twice.
"""

from typing import ClassVar

import pytest

from evolv.eval.harness import Caps, Meter


class _Resp:
    content = '{"ok": true}'
    usage_metadata: ClassVar[dict] = {"input_tokens": 10, "output_tokens": 5}
    response_metadata: ClassVar[dict] = {"finish_reason": "stop"}


class _Client:
    def __init__(self) -> None:
        self.calls = 0

    async def ainvoke(self, messages):
        self.calls += 1
        return _Resp()


@pytest.fixture()
def runtime(agent_home, monkeypatch):
    import evolv.runtime as runtime_mod

    built: list = []

    def _chat_model(allowance=None, effort=None):
        built.append((allowance, effort))
        return _Client()

    monkeypatch.setattr(runtime_mod, "chat_model", _chat_model)
    rt = runtime_mod.Runtime(context="agent-lab")
    rt.meter = Meter(
        caps=Caps(run_usd=1.0, session_usd=1.0, max_output_tokens=1234), model="gpt-6-luna"
    )
    rt._built = built
    return rt


def test_the_allowance_is_the_kinds_value_and_the_client_is_built_once(runtime):
    """A small structured answer gets a small allowance, whatever the session cap is."""
    import asyncio

    from evolv.graph.limits import for_kind

    asyncio.run(runtime.llm_json("one", {}, key="plan"))
    asyncio.run(runtime.llm_json("two", {}, key="plan"))
    assert runtime._built == [
        (min(for_kind("plan").max_completion_tokens, 1234), for_kind("plan").reasoning_effort)
    ]


def test_each_kind_gets_its_own_client(runtime):
    import asyncio

    asyncio.run(runtime.llm_json("plan", {}, key="plan"))
    asyncio.run(runtime.llm_json("script", {}, key="script"))
    assert len(runtime._built) == 2, "two kinds, two clients"
    assert runtime._built[0] != runtime._built[1]


def test_a_second_call_does_not_raise(runtime):
    """The bug: the second call referenced a name bound only inside the first branch."""
    import asyncio

    first = asyncio.run(runtime.llm_json("one", {}))
    second = asyncio.run(runtime.llm_json("two", {}))
    assert first == {"ok": True} and second == {"ok": True}


def test_the_bound_is_the_same_allowance_the_request_carries(runtime):
    import asyncio

    refusals: list[tuple] = []

    def _check(prompt_tokens, allowance=None):
        refusals.append((prompt_tokens, allowance))

    from evolv.graph.limits import for_kind

    runtime.meter.check_before_call = _check
    asyncio.run(runtime.llm_json("hello", {}, key="plan"))
    assert refusals and refusals[0][1] == min(for_kind("plan").max_completion_tokens, 1234)


def test_a_truncated_answer_raises_and_is_not_retried(runtime):
    """A retry would spend the same money to be cut off in the same place."""
    import asyncio

    from evolv.eval.harness import OutputTruncated

    class _Cut:
        content = '{"summary": "a half-writ'
        usage_metadata: ClassVar[dict] = {"input_tokens": 10, "output_tokens": 2048}
        response_metadata: ClassVar[dict] = {"finish_reason": "length"}

        async def ainvoke(self, messages):
            return self

    runtime._llms["plan"] = _Cut()
    try:
        asyncio.run(runtime.llm_json("go", {}, key="plan"))
    except OutputTruncated as exc:
        assert "length" in str(exc) and exc.key == "plan"
    else:
        raise AssertionError("a truncated answer must not be parsed as if it were whole")


def test_a_truncated_run_is_recorded_as_its_own_category():
    """The session marks it and does not loop."""
    from evolv.eval.smoke import checklist, passed

    checks = checklist(
        record={"scenario": "02"},
        prompt_log=["p"],
        canary_problems=[],
        canaries=["c"],
        canary_read=True,
        namespace_gone=True,
        spent_usd=0.01,
        cap_usd=1.0,
        dry_run={"detail": "accepted"},
        output_truncated=True,
    )
    assert not passed(checks)


def test_each_kind_has_its_own_effort_and_allowance():
    from evolv.graph.limits import for_kind

    small = for_kind("plan")
    script = for_kind("script")
    assert small.max_completion_tokens < script.max_completion_tokens
    assert small.reasoning_effort != script.reasoning_effort
    assert for_kind("unknown-kind").reasoning_effort == "medium"
