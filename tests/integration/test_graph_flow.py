"""End-to-end graph behaviour against a fake cluster and a scripted model."""

from langgraph.types import Command

from evolv.graph.builder import build_graph
from evolv.tools.manifest import ToolRegistry
from tests.conftest import (
    FIX_RESPONSE,
    NETPOL_SCRIPT,
    SCRIPT_RESPONSE,
    FakeLLM,
    FakeRuntime,
    conclusive_rca,
    plan_with_gap,
)


def _t1_rca(deps):
    """RCA citing the T1 evidence id, resolved when the model is asked."""
    return {**conclusive_rca(), "evidence_ids": [deps.t1_evidence]}


def plan_without_gap():
    return {
        "hypotheses": [
            {"statement": "policy present", "falsifying_check": "list policies"}
        ],
        "next_calls": [
            {
                "tier": "T1",
                "tool": "list_network_policies",
                "args": {"namespace": "default"},
            }
        ],
        "capability_gap": "",
    }


def _llm():
    return FakeLLM(
        {
            'Return only a JSON object:\n{"hypotheses"': [plan_with_gap()],
            "Write a single Python script": [SCRIPT_RESPONSE],
            "Return JSON only, matching this schema": [conclusive_rca()],
            "Root cause:": [FIX_RESPONSE],
            "": [conclusive_rca()] * 10,
        }
    )


async def test_full_run_with_promotion_and_second_run_uses_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    llm = _llm()
    deps = FakeRuntime(tmp_path, llm)
    graph = build_graph(deps, checkpointer=deps.checkpointer)
    cfg = {"configurable": {"thread_id": "fp-minikube:t1"}}
    state = {
        "context": "minikube",
        "namespace": "default",
        "target": "networkpolicies/default-deny",
        "symptom": "web service times out",
    }

    out = await graph.ainvoke(state, cfg, durability="sync")
    assert out.get("__interrupt__"), "promotion must interrupt for review"
    payload = out["__interrupt__"][0].value
    assert payload["kind"] == "tool_promotion" and payload["gates_passed"]
    assert "networkpolicies" in " ".join(payload["api_calls"])
    assert payload["script"] == NETPOL_SCRIPT, "the modal edits the real script"
    assert deps.sandbox_calls == 1
    assert deps.registry.scan() == {}, "nothing is written before the human approves"

    # Edit first: the edited script becomes the candidate and review repeats.
    edited = NETPOL_SCRIPT + "# edited\n"
    out = await graph.ainvoke(Command(resume={"action": "edit", "code": edited}), cfg)
    assert out.get("__interrupt__")
    assert out["__interrupt__"][0].value["script"] == edited
    assert "# edited" in out["__interrupt__"][0].value["diff"]
    assert deps.registry.scan() == {}

    out = await graph.ainvoke(
        Command(resume={"action": "approve", "approver": "alice"}), cfg
    )
    assert out["rca"]["status"] == "conclusive"
    assert out["rca"]["root_cause"]["cls"] == "network_policy"
    assert "list_network_policies" in deps.registry.scan()
    manifest = deps.registry.get("list_network_policies")[0]
    assert manifest.provenance.approved_by == "alice"
    assert (tmp_path / "tools" / ".git").exists()
    assert any(r["event"] == "tool.promoted" for r in deps.audit.records())
    run_py = tmp_path / "tools" / "list_network_policies" / "run.py"
    assert run_py.read_text() == edited, "the operator's edit is what gets committed"
    # The runbook was saved, unverified.
    saved = deps.runbooks.all("fp-minikube")
    assert saved and not saved[0].verified

    # Run 2: the planner sees the promoted tool, no synthesis, T1 invoked.
    cfg2 = {"configurable": {"thread_id": "fp-minikube:t2"}}
    llm.set(
        {
            "Return only a JSON object": [plan_without_gap()],
            "Return JSON only, matching this schema": [lambda: _t1_rca(deps)],
            "Root cause:": [FIX_RESPONSE],
            "": [lambda: _t1_rca(deps)] * 3,
        }
    )
    out2 = await graph.ainvoke(state, cfg2, durability="sync")
    assert deps.sandbox_calls == 1, "run 2 never enters synthesize_and_sandbox"
    assert deps.promoted_calls == [("list_network_policies", {"namespace": "default"})]
    assert 'Return only a JSON object:\n{"hypotheses"' in "\n".join(llm.calls)
    assert out2["rca"]["status"] == "conclusive", out2["rca"]
    ledger = out2["evidence"]
    ids = {e["id"] for e in ledger}
    assert set(out2["rca"]["evidence_ids"]) <= ids, "every citation resolves"
    assert deps.t1_evidence in {e.get("sha") for e in ledger}, "the T1 call was cited"


async def test_reject_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    deps = FakeRuntime(tmp_path, _llm())
    graph = build_graph(deps, checkpointer=deps.checkpointer)
    cfg = {"configurable": {"thread_id": "fp-minikube:t3"}}
    await graph.ainvoke(
        {"context": "minikube", "namespace": "default", "symptom": "timeouts"}, cfg
    )
    out = await graph.ainvoke(
        Command(resume={"action": "reject", "note": "not generic"}), cfg
    )
    assert deps.registry.scan() == {}
    assert out["review_decision"]["action"] == "reject"
    assert not any(r["event"] == "tool.promoted" for r in deps.audit.records())


async def test_tampered_tool_is_refused_after_promotion(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    deps = FakeRuntime(tmp_path, _llm())
    graph = build_graph(deps, checkpointer=deps.checkpointer)
    cfg = {"configurable": {"thread_id": "fp-minikube:t4"}}
    await graph.ainvoke(
        {"context": "minikube", "namespace": "default", "symptom": "x"}, cfg
    )
    await graph.ainvoke(Command(resume={"action": "approve"}), cfg)
    run_py = tmp_path / "tools" / "list_network_policies" / "run.py"
    run_py.write_text(run_py.read_text() + "print('pwned')\n")
    reg = ToolRegistry(tmp_path / "tools")
    assert "list_network_policies" not in reg.scan()
    assert "hash mismatch" in reg.errors()["list_network_policies"]
