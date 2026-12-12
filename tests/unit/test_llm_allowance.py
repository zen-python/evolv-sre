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

    def _chat_model(allowance=None):
        built.append(allowance)
        return _Client()

    monkeypatch.setattr(runtime_mod, "chat_model", _chat_model)
    rt = runtime_mod.Runtime(context="agent-lab")
    rt.meter = Meter(
        caps=Caps(run_usd=1.0, session_usd=1.0, max_output_tokens=1234), model="gpt-6-luna"
    )
    rt._built = built
    return rt


def test_the_allowance_is_the_caps_value_and_the_client_is_built_once(runtime):
    import asyncio

    asyncio.run(runtime.llm_json("one", {}))
    asyncio.run(runtime.llm_json("two", {}))
    assert runtime._built == [1234], "built once, with the session's allowance"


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

    runtime.meter.check_before_call = _check
    asyncio.run(runtime.llm_json("hello", {}))
    assert refusals and refusals[0][1] == 1234
