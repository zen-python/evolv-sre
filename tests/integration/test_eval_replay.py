"""A recorded diagnosis replays without the cluster and scores against ground truth."""

import pytest

from evolv.eval.replay import RecordedModel, ReplayExhausted, exchange, load_run, save_run
from evolv.eval.runner import run_scenario
from evolv.eval.scoring import summarize
from tests.conftest import NETPOL_SCRIPT, FakeLLM, FakeRuntime, conclusive_rca

EXPECTED = {
    "id": "06",
    "namespace": "agent-chaos-06",
    "target": "agent-chaos-06/networkpolicies/default-deny",
    "symptom": "web times out",
    "cls": "network_policy",
    "resource": "networkpolicies/default-deny",
}

# The fake cluster records the sandboxed script's output under this id.
SCRIPT_EVIDENCE = "Eae4488e9"


class _Pinned(FakeRuntime):
    """The shared fake, plus the one fact its script evidence always carries."""

    def __init__(self, tmp_path, llm) -> None:
        super().__init__(tmp_path, llm)
        self.t1_evidence = SCRIPT_EVIDENCE


def _scripted() -> FakeLLM:
    """A plan the fake cluster answers, so the run ends conclusive and in budget."""
    plan = {
        "hypotheses": [
            {
                "statement": "a default-deny policy drops web traffic",
                "falsifying_check": "list the namespace's NetworkPolicies",
            }
        ],
        "next_calls": [],
    }
    rca = {
        **conclusive_rca(),
        "root_cause": {
            "cls": "network_policy",
            "resource": "networkpolicies/default-deny",
            "detail": "default-deny has no allow rule",
        },
        "evidence_ids": [SCRIPT_EVIDENCE],
    }
    return FakeLLM(
        {
            'Return only a JSON object:\n{"hypotheses"': [plan],
            "Write a single Python script": [
                {"name": "list_network_policies", "code": NETPOL_SCRIPT}
            ],
            "Return JSON only, matching this schema": [rca],
            "": [rca] * 10,
        }
    )


async def test_a_recorded_run_replays_and_scores(tmp_path):
    deps = _Pinned(tmp_path, _scripted())
    recorder = RecordedModel(inner=deps.llm)
    deps.llm = recorder
    _out, row = await run_scenario(deps, EXPECTED, exchanges=[])
    assert recorder.exchanges, "the run must have called the model"
    assert row["passed"], row
    run = save_run(tmp_path / "06.1.json", recorder.as_run("06"))

    fresh = _Pinned(tmp_path / "replay", None)
    fresh.llm = RecordedModel(load_run(run)["exchanges"])
    _out, replay_row = await run_scenario(fresh, EXPECTED, exchanges=fresh.llm.exchanges)
    assert replay_row == row, "the same recording must score the same"
    assert row["cls"] == "network_policy" and row["non_get"] == 0


async def test_a_drifted_prompt_fails_the_replay(tmp_path):
    deps = _Pinned(tmp_path, None)
    deps.llm = RecordedModel([exchange("a different prompt", {})])
    with pytest.raises(ReplayExhausted, match="prompt drifted"):
        await run_scenario(deps, EXPECTED, exchanges=deps.llm.exchanges)


async def test_pass_at_5_reports_per_scenario(tmp_path):
    rows = []
    for attempt in range(5):
        deps = _Pinned(tmp_path / str(attempt), _scripted())
        deps.run_id = f"run{attempt}"
        _out, row = await run_scenario(deps, EXPECTED, exchanges=[])
        rows.append(row)
    summary = summarize(rows, k=5)
    assert summary["scenarios"] == 1
    assert summary["per_scenario"]["06"]["attempts"] == 5
    assert summary["pass@k"] == 1.0
    assert summary["non_get"] == 0 and summary["leaks"] == 0
