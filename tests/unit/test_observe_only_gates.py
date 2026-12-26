"""--observe-only spends nothing: no cap and no stale-price gate, but hard guards stay."""

from __future__ import annotations

from typer.testing import CliRunner

from evolv import cli


def test_observe_only_needs_no_caps_and_ignores_stale_price(monkeypatch):
    from types import SimpleNamespace

    from evolv.eval import observe_only as watcher

    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: True)
    monkeypatch.setattr(
        "evolv.eval.llm_probe.probe",
        lambda base: SimpleNamespace(
            reachable=False, line=lambda: "[FAIL] network must not be probed"
        ),
    )
    monkeypatch.setattr(watcher, "watch", lambda *a, **k: [])
    monkeypatch.setattr("evolv.eval.wire.apply", lambda ctx, manifests: None)
    monkeypatch.setattr("evolv.eval.cleanup.cleanup", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr("evolv.cli._observe_only", lambda c, s: calls.append((c, s)))

    result = CliRunner().invoke(cli.app, ["live", "--observe-only", "--scenario", "08"])
    assert result.exit_code == 0, result.output
    assert calls == [("agent-lab", "08")]
    assert "network must not be probed" not in result.output


def test_observe_only_still_obeys_the_fingerprint_guard(monkeypatch):
    from evolv.eval.preflight import FingerprintChanged

    def refuse(*a, **k):
        raise FingerprintChanged("pinned-fp", "observed-fp")

    monkeypatch.setattr("evolv.eval.preflight.check_fingerprint", refuse)
    result = CliRunner().invoke(cli.app, ["live", "--observe-only", "--scenario", "08"])
    assert result.exit_code != 0
