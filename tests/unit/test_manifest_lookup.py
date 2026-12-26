"""One manifest lookup serves --observe-only, --plan and esre live, with named errors."""

from __future__ import annotations

import pytest

from evolv.chaos import expected, manifest_for

# Sealed 33 and 34 are coverage tests with no detector; their manifests are deliberately
# held sealed pending a reviewed hash update, so they are excluded from this resolution test.
SEALED_EXEMPTION = {"33", "34"}


@pytest.mark.parametrize(
    "sid",
    [str(e["id"]) for e in expected() if str(e["id"]) not in SEALED_EXEMPTION],
)
def test_every_unsealed_scenario_resolves_to_a_manifest(sid):
    entry = next(e for e in expected() if str(e["id"]) == sid)
    path, docs = manifest_for(sid)
    assert path.exists()
    assert any(
        d.get("kind") == "Namespace" and d["metadata"]["name"] == entry["namespace"] for d in docs
    ), f"{sid}: {path} has no namespace {entry['namespace']}"


def test_08_resolves_to_the_bundled_manifest():
    path, docs = manifest_for("08")
    assert path.name == "05_service_netpol_config_readiness.yaml"
    assert any(
        d.get("kind") == "Namespace" and d["metadata"]["name"] == "agent-chaos-08" for d in docs
    )


def test_an_unknown_scenario_has_a_named_error():
    with pytest.raises(Exception) as caught:
        manifest_for("99")
    assert getattr(caught.value, "code", "") == "unknown_scenario"


@pytest.mark.parametrize("sid", sorted(SEALED_EXEMPTION))
def test_sealed_scenarios_have_a_named_error(sid):
    with pytest.raises(Exception) as caught:
        manifest_for(sid)
    assert getattr(caught.value, "code", "") == "sealed_scenario"


def test_a_missing_manifest_has_a_named_error(monkeypatch):
    import evolv.chaos as chaos

    monkeypatch.setattr(chaos, "scenarios", lambda: [])
    with pytest.raises(Exception) as caught:
        manifest_for("08")
    assert getattr(caught.value, "code", "") == "manifest_missing"


def test_observe_only_uses_the_same_lookup(monkeypatch):
    from evolv.cli import _observe_only
    from evolv.eval import observe_only as watcher

    seen = {}
    monkeypatch.setattr(watcher, "watch", lambda *a, **k: [])
    monkeypatch.setattr(
        "evolv.eval.wire.apply",
        lambda ctx, manifests: seen.setdefault("applied", manifests),
    )
    monkeypatch.setattr("evolv.eval.cleanup.cleanup", lambda *a, **k: None)
    _observe_only("agent-lab", "08")
    assert seen["applied"] and any(
        d.get("kind") == "Namespace" and d["metadata"]["name"].startswith("agent-chaos-08")
        for d in seen["applied"]
    )
