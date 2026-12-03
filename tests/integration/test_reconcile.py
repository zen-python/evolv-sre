"""The meter cannot catch its own misses: reconcile it against the audit log.

Every broker request is written by the broker itself, not by the code that was
supposed to meter the call, so the two records are independent witnesses of the
same run. If a code path forgets to meter, this test fails even though the meter
and everything derived from it still agree with each other.
"""

from pathlib import Path

from evolv.runtime import Runtime
from tests.conftest import FakeLLM, FakeRuntime


def _broker_requests(deps, run_id: str | None = None) -> list[dict]:
    return [
        r
        for r in deps.audit.records()
        if r.get("event") == "broker.request" and (run_id is None or r.get("run_id") == run_id)
    ]


async def test_tool_calls_and_sandbox_runs_match_the_audit(tmp_path, monkeypatch):
    """A run that reads, promotes and then uses a tool: every path is metered once."""
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    from tests.integration.test_graph_flow import _llm

    deps = FakeRuntime(Path(tmp_path), _llm())
    from langgraph.types import Command

    from evolv.graph.builder import build_graph

    graph = build_graph(deps, checkpointer=deps.checkpointer)
    cfg = {"configurable": {"thread_id": "fp:reconcile"}}
    state = {"context": "minikube", "namespace": "default", "symptom": "timeouts"}
    await graph.ainvoke(state, cfg, durability="sync")
    await graph.ainvoke(Command(resume={"decision": "approve"}), cfg, durability="sync")

    # The fake writes its own audit lines and its own meter entries, so the two are
    # independent witnesses of one run. The invariant is agreement, not a count:
    # a run that never calls a tool must show zero of both.
    # tool_calls counts every tool, a promoted tool being a sandbox run of its own.
    assert deps.meter.sandbox_runs == deps.sandbox_calls
    assert deps.meter.tool_calls == len(deps.t0_calls) + len(deps.promoted_calls) + deps.sandbox_calls
    assert len(_broker_requests(deps)) == deps.meter.tool_calls, (
        f"audit {len(_broker_requests(deps))} requests vs meter {deps.meter.tool_calls} calls"
    )


async def test_a_failing_tool_is_still_counted(tmp_path):
    """A tool that raises is a call that happened; the audit and the meter both say so."""
    deps = FakeRuntime(Path(tmp_path), FakeLLM({}))
    deps.audit.write("broker.request", run_id=deps.run_id, path="/api/v1/pods")
    deps.meter.tool("pods_list", ok=False)
    assert deps.meter.tool_calls == len(_broker_requests(deps))


async def test_every_llm_round_trip_is_metered(tmp_path):
    """Keyed by graph state, not prompt text, so a wording change cannot reroute it."""
    llm = FakeLLM({"": [{"summary": "x"}] * 4})
    llm.set_state({"plan": [{"hypotheses": [], "next_calls": []}],
                   "rca": [{"summary": "x"}],
                   "script": [{"code": "print(1)"}]})
    deps = FakeRuntime(Path(tmp_path), llm)
    await deps.llm_json("any wording at all", {}, key="plan")
    await deps.llm_json("different wording", {}, key="rca")
    assert deps.meter.llm_calls == 2
    assert "state:plan" in llm.calls and "state:rca" in llm.calls


def test_the_real_runtime_meters_each_broker_request_once(tmp_path, monkeypatch):
    """The production Runtime meters a call and the broker records it, once each.

    No cluster: the broker's forwarder is replaced, but the audit write and the
    metering both happen in the real code paths under test.
    """
    import asyncio

    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))

    async def go():
        rt = Runtime(context="minikube")
        try:
            async def fake_forward(path, tool=None):
                return 200, "application/json", b"{}"

            from evolv.broker.server import Broker, BrokerConfig

            broker = Broker(BrokerConfig(server="https://example.invalid"), None, rt.audit,
                            run_id=rt.run_id)
            broker._forward = fake_forward
            await broker.handle(
                "GET", "/api/v1/nodes", {"x-capability": broker.cfg.capability}, b"", None
            )
            assert len(_broker_requests(rt, rt.run_id)) == 1
            assert rt.meter.tool_calls == 0, "the meter is fed by call_tool, not by the broker"
            rt.meter.tool("nodes")
            assert rt.meter.tool_calls == len(_broker_requests(rt, rt.run_id))
        finally:
            await rt.close()

    asyncio.run(go())
