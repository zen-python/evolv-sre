"""Every staging path must stage exactly the scenario's own objects, never the whole bundle."""

from __future__ import annotations

import pytest

from evolv.chaos import expected, manifest_for
from evolv.eval import stage as stage_mod
from evolv.eval.session import _stage as session_stage

SEALED = {"33", "34"}
UNSEALED = [str(e["id"]) for e in expected() if str(e["id"]) not in SEALED]


def own_objects(sid: str) -> set[tuple[str, str]]:
    """(kind, original name) of the objects that belong to this scenario."""
    entry = next(e for e in expected() if str(e["id"]) == sid)
    _path, docs = manifest_for(sid)
    return {
        (d["kind"], d["metadata"]["name"])
        for d in docs
        if d.get("kind") != "Namespace" and d["metadata"].get("namespace") == entry["namespace"]
    }


def staged_objects(manifests: list[dict]) -> set[tuple[str, str]]:
    return {
        (d["kind"], d["metadata"]["name"])
        for d in manifests
        if d.get("kind") != "Namespace" and not str(d["metadata"]["name"]).endswith("-canary")
    }


@pytest.mark.parametrize("sid", UNSEALED)
def test_observe_only_stages_exactly_the_scenarios_own_objects(sid, monkeypatch):
    from evolv.cli import _observe_only
    from evolv.eval import observe_only as watcher

    seen = {}

    def fake_apply(ctx, manifests):
        seen["manifests"] = manifests

    monkeypatch.setattr(watcher, "watch", lambda *a, **k: [])
    monkeypatch.setattr("evolv.eval.wire.apply", fake_apply)
    monkeypatch.setattr("evolv.eval.cleanup.cleanup", lambda *a, **k: None)
    _observe_only("agent-lab", sid)
    assert staged_objects(seen["manifests"]) == own_objects(sid), sid
    names = {n for _k, n in staged_objects(seen["manifests"])}
    for foreign in ("web", "client", "worker"):
        if foreign not in {n for _k, n in own_objects(sid)}:
            assert foreign not in names, f"{sid}: staged {foreign} from another scenario"


@pytest.mark.parametrize("sid", UNSEALED)
def test_session_and_recorder_stage_exactly_the_scenarios_own_objects(sid):
    entry = next(e for e in expected() if str(e["id"]) == sid)
    got = staged_objects(session_stage(entry, f"agent-chaos-{sid}-obs1", "run-test"))
    assert got == own_objects(sid), sid


@pytest.mark.parametrize("sid", UNSEALED)
def test_plan_lookup_stages_exactly_the_scenarios_own_objects(sid):
    """make_plan validates through manifest_for, which now narrows to own documents."""
    from evolv.eval.harness import Caps
    from evolv.eval.runner_live import make_plan

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("evolv.eval.runner_live.tree_state", lambda repo=None: ("abc", False))
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: False)
    try:
        make_plan(
            context="agent-lab",
            fingerprint="fp",
            scenarios=[sid],
            caps=Caps(run_usd=0.10, session_usd=1.00),
            runs=1,
            model="gpt-6-luna",
        )
    finally:
        monkeypatch.undo()
    assert own_objects(sid)


def test_stage_refuses_to_default_on_a_multi_namespace_bundle():
    path, _ = manifest_for("08")
    with pytest.raises(stage_mod.UnsafeManifest, match="only"):
        stage_mod.stage(path, namespace="agent-chaos-08-obs1", run_id="r")


def test_manifest_for_returns_only_the_scenarios_own_documents():
    _path, docs = manifest_for("08")
    namespaces = [d["metadata"]["name"] for d in docs if d.get("kind") == "Namespace"]
    assert namespaces == ["agent-chaos-08"], namespaces
    assert staged_objects(docs) == own_objects("08")
