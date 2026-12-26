"""--accept-fingerprint records the pin locally, with typed confirmation, no cluster call."""

from __future__ import annotations

from typer.testing import CliRunner

from evolv import cli


def test_accept_fingerprint_is_pure_local(monkeypatch, tmp_path):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    from evolv import config

    config.reset_settings()
    monkeypatch.setattr(
        "evolv.eval.llm_probe.probe", lambda base: (_ for _ in ()).throw(AssertionError("network"))
    )
    monkeypatch.setattr(
        "evolv.runtime.Runtime", lambda *a, **k: (_ for _ in ()).throw(AssertionError("cluster"))
    )

    result = CliRunner().invoke(
        cli.app,
        ["live", "--accept-fingerprint", "d3d123e6749457d3", "--confirm", "agent-lab"],
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "fingerprint").read_text().strip() == "d3d123e6749457d3"
    config.reset_settings()


def test_accept_fingerprint_requires_typed_confirmation(monkeypatch, tmp_path):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    from evolv import config

    config.reset_settings()
    result = CliRunner().invoke(cli.app, ["live", "--accept-fingerprint", "d3d123e6749457d3"])
    assert result.exit_code != 0
    assert not (tmp_path / "fingerprint").exists(), "a refusal must not write the pin"
    config.reset_settings()
