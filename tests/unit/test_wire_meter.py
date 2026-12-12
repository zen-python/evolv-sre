"""The session meter is the runtime's meter, or the report reads zero forever."""

from evolv.eval.harness import Caps, Meter


class _Graph:
    def __init__(self, out):
        self.out = out

    async def ainvoke(self, state, config, durability=None):
        return self.out

    async def astream(self, state, config, stream_mode=None, durability=None):
        """One update per node, in the shape the real graph streams: `{node: partial}`."""
        for index, key in enumerate(self.out):
            yield {f"node{index}": {key: self.out[key]}}

    async def aget_state(self, config):
        return type("S", (), {"values": self.out})()


class _RT:
    def __init__(self, context: str) -> None:
        self.context = context
        self.model = "gpt-6-luna"
        self.meter = Meter(model="", caps=Caps())
        self.settings = type("S", (), {"checkpoints_db": None})()

    async def connect(self, context):
        pass

    async def close(self):
        pass


def test_run_agent_shares_the_session_meter_and_reports_the_fix(monkeypatch):
    import evolv.eval.wire as wire
    import evolv.graph.builder as builder
    import evolv.memory.checkpoints as checkpoints
    import evolv.runtime as runtime_mod

    out = {
        "steps": 5,
        "rca": {"root_cause": {"cls": "crash_oom"}},
        "fix": {
            "patch": [{"op": "replace", "path": "/spec/x", "value": 1}],
            "target": {"kind": "Deployment", "name": "hog"},
        },
    }
    monkeypatch.setattr(runtime_mod, "Runtime", _RT)
    monkeypatch.setattr(builder, "build_graph", lambda rt, checkpointer=None: _Graph(out))

    class _CM:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr(checkpoints, "open_checkpointer", lambda p: _CM())

    session_meter = Meter(model="", caps=Caps())
    state_out: dict = {}
    got = wire.run_agent(
        "agent-lab", "agent-chaos-02-x", {"target": "x"}, meter=session_meter, state_out=state_out
    )
    assert got == out
    assert session_meter.model == "gpt-6-luna", "pricing needs the real model name"
    assert state_out["fix"]["target"]["name"] == "hog", "the dry run reads this"
