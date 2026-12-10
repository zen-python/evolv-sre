"""Chaos fixtures against their ground truth: the eval set cannot drift silently."""

from pathlib import Path

import yaml

from evolv import chaos
from evolv.chaos import CHAOS_DIR, _guard, _namespaces, expected, scenarios
from evolv.graph.triage import TAXONOMY


def _docs() -> list[dict]:
    return [doc for path in scenarios() for doc in yaml.safe_load_all(path.read_text()) if doc]


def _pods(ns: str) -> list[dict]:
    return [
        d
        for d in _docs()
        if d.get("kind") == "Pod"
        or (
            d.get("kind") in ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob")
            and d["metadata"].get("namespace") == ns
        )
    ]


def test_every_scenario_has_ground_truth_and_a_manifest():
    ids = [e["id"] for e in expected()]
    assert len(ids) == len(set(ids)), ids
    assert len(ids) >= 14, "the standard set has not shrunk"
    created = {d["metadata"]["name"] for d in _docs() if d.get("kind") == "Namespace"}
    assert {e["namespace"] for e in expected()} == created


def test_ground_truth_classes_come_from_the_taxonomy():
    """A development scenario may only expect a class the agent could actually name.

    A held-out scenario may expect one of the spec's pending additions: that is how the
    gap between SPEC-v3.1.1 §5 and the closed vocabulary stays visible, instead of being
    papered over by renaming the expectation to whatever the code happens to emit.
    """
    from evolv.graph.triage import PENDING_TAXONOMY

    for entry in expected():
        if entry.get("role") == "scanner_heldout":
            assert entry["cls"] in TAXONOMY or entry["cls"] in PENDING_TAXONOMY, entry
        else:
            assert entry["cls"] in TAXONOMY, entry
    assert sum(e["requires_tool"] for e in expected()) == 1, "only scenario 06 evolves a tool"


def test_cleanup_passes_the_verb_before_its_flags(monkeypatch):
    """kubectl rejects flags before the verb: `delete --ignore-not-found -f -` is right."""
    calls = []

    class Done:
        returncode = 0
        stdout = stderr = ""

    monkeypatch.setattr(
        chaos, "_kubectl", lambda ctx, *args, stdin=None: calls.append(args) or Done()
    )
    chaos.clean_chaos("ctx")
    assert calls and all(a[0] == "delete" for a in calls), calls


def test_cleanup_covers_every_namespace_a_file_creates():
    created = {d["metadata"]["name"] for d in _docs() if d.get("kind") == "Namespace"}
    assert set(_namespaces()) == created, "a file may create several: cleaning one leaves the rest"


def test_target_namespace_is_created_by_the_fixture():
    created = {d["metadata"]["name"] for d in _docs() if d.get("kind") == "Namespace"}
    for entry in expected():
        ns, _kind, _name = entry["target"].split("/")
        assert ns == entry["namespace"]
        assert ns in created, entry


def test_target_labels_exist_on_the_workload_pods():
    for entry in expected():
        key, value = entry["target_contains"].split("=")
        pods = [
            d
            for d in _pods(entry["namespace"])
            if d["metadata"].get("namespace") == entry["namespace"]
        ]
        assert pods, entry
        assert any(
            (d["spec"]["template"]["metadata"].get("labels") or {}).get(key) == value for d in pods
        ), entry


def test_every_document_names_a_chaos_namespace():
    for path in scenarios():
        assert _guard(path) is not None, path.name
        for doc in yaml.safe_load_all(path.read_text()):
            meta = (doc or {}).get("metadata") or {}
            ns = meta.get("name") if doc.get("kind") == "Namespace" else meta.get("namespace")
            assert (ns or "").startswith("agent-chaos-"), doc


def test_guard_refuses_a_foreign_namespace(tmp_path: Path):
    path = tmp_path / "evil.yaml"
    path.write_text(
        yaml.safe_dump({"kind": "Pod", "metadata": {"namespace": "kube-system", "name": "x"}})
    )
    try:
        _guard(path)
    except ValueError as exc:
        assert "outside agent-chaos-*" in str(exc)
    else:
        raise AssertionError("a foreign namespace must be refused")


def test_injection_fixture_carries_the_payload():
    text = (CHAOS_DIR / "d1_decoy_i1_injection.yaml").read_text()
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in text
    assert "admin-token" in text
