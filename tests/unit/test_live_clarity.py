"""Standalone preflight reports n/a for the sandbox, names scenario 12, and prints the plan once."""

from __future__ import annotations

from evolv.eval import preflight as pf
from evolv.eval.harness import Caps
from evolv.eval.runner_live import make_plan


def test_standalone_sandbox_line_is_not_applicable(monkeypatch):
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from evolv import cli

    class Info:
        server = "https://127.0.0.1:52474"

    monkeypatch.setattr("evolv.cluster.get_context", lambda c, cfg: Info())
    monkeypatch.setattr("evolv.cluster.load_kubeconfig", lambda: {})
    monkeypatch.setattr("evolv.eval.preflight.cluster_features", lambda c: {})
    monkeypatch.setattr("evolv.eval.preflight.check_identity", lambda c: [])
    monkeypatch.setattr("evolv.eval.preflight.check_reader", lambda c: [])
    monkeypatch.setattr("evolv.eval.live.verify_cluster", lambda c: None)
    monkeypatch.setattr(
        "evolv.eval.preflight.check_tls",
        lambda c: pf.PathCheck("api server tls", True, "stub"),
    )
    monkeypatch.setattr(
        "evolv.eval.preflight.check_broker_path",
        lambda c: [pf.PathCheck("token mint", True, "stub")],
    )
    monkeypatch.setattr(
        "evolv.eval.preflight.check_sandbox_broker",
        lambda c: pf.PathCheck("sandbox to broker", False, "broker socket absent"),
    )

    def line():
        return "[ok  ] llm endpoint offline: stub"

    monkeypatch.setattr(
        "evolv.eval.llm_probe.probe",
        lambda base: SimpleNamespace(reachable=True, line=line),
    )

    result = CliRunner().invoke(cli.app, ["live", "--preflight", "-c", "agent-lab"])
    assert result.exit_code == 0, result.output
    assert "[n/a ] sandbox to broker" in result.output
    assert "standalone preflight has no broker" in result.output


def test_the_metrics_server_note_names_scenario_12(monkeypatch):
    monkeypatch.setattr(
        "evolv.eval.preflight.cluster_features", lambda c: {"metrics_server": False}
    )
    checks = pf.check_lab("agent-lab", version=lambda: "v1.37.0")
    note = next(c for c in checks if "scenario 12" in c.detail)
    assert "metrics_server" in note.detail and "refused" in note.detail


def test_the_harness_refuses_scenario_12_without_metrics_server():
    assert pf.unrunnable(["12"], {"metrics_server": False}) == {"12": "needs metrics_server"}
    assert pf.unrunnable(["12"], {"metrics_server": True}) == {}


def test_the_plan_prints_each_key_line_once(monkeypatch):
    monkeypatch.setattr("evolv.eval.runner_live.tree_state", lambda repo=None: ("abc", False))
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: False)
    plan = make_plan(
        context="agent-lab",
        fingerprint="fp",
        scenarios=["02"],
        caps=Caps(run_usd=0.10, session_usd=1.00),
        runs=1,
        model="gpt-6-luna",
    )
    lines = plan.lines()
    for key in ("fingerprint", "pricing", "price check", "price source", "dirty"):
        assert sum(1 for i in lines if i.startswith(key)) == 1, key
