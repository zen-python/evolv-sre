"""Staging: structural renames, an unsafe-object deny list, and cleanup on a failed apply."""

import subprocess

import pytest
import yaml

from evolv.chaos import scenarios
from evolv.eval.cleanup import LABEL, may_delete
from evolv.eval.precondition import NotManifested, wait_for
from evolv.eval.stage import UnsafeManifest, apply_all, documents, stage


@pytest.mark.parametrize("path", scenarios(), ids=[p.name for p in scenarios()])
def test_every_scenario_stages_into_the_run_namespace(path):
    first = next(
        d["metadata"]["name"].removeprefix("agent-chaos-")
        for d in documents(path)
        if d.get("kind") == "Namespace"
    )
    manifests = stage(path, namespace=f"agent-chaos-{first}-run42", run_id="run42", only=first)
    assert manifests
    for obj in manifests:
        meta = obj["metadata"]
        if obj["kind"] == "Namespace":
            assert meta["name"] == f"agent-chaos-{first}-run42", (
                "the scenario's namespace is the run's"
            )
        else:
            assert meta["namespace"] == f"agent-chaos-{first}-run42"
        assert meta["labels"][LABEL] == "run42"
        assert obj["kind"] not in {"ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition"}


def test_the_original_files_are_untouched(tmp_path):
    path = scenarios()[0]
    before = path.read_text()
    stage(path, namespace="agent-chaos-01-x", run_id="r", only="01")
    assert path.read_text() == before


def test_a_cluster_scoped_object_is_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "apiVersion": "rbac.authorization.k8s.io/v1",
                "kind": "ClusterRole",
                "metadata": {"name": "evil"},
            }
        )
    )
    with pytest.raises(UnsafeManifest, match="may not carry"):
        stage(path, namespace="agent-chaos-01-x", run_id="r")


def test_an_object_outside_a_chaos_namespace_is_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text(
        yaml.safe_dump(
            {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "p", "namespace": "default"}}
        )
    )
    with pytest.raises(UnsafeManifest, match="not in an agent-chaos"):
        stage(path, namespace="agent-chaos-01-x", run_id="r")


def test_a_run_namespace_outside_the_prefix_is_refused():
    with pytest.raises(UnsafeManifest, match="must start with agent-chaos-"):
        stage(scenarios()[0], namespace="default", run_id="r")


def test_apply_is_an_argv_list_with_no_shell():
    seen = []

    def run(argv):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    apply_all("agent-lab", [{"kind": "Pod", "metadata": {"name": "p"}}], run=run)
    assert isinstance(seen[0], list) and seen[0][:5] == [
        "kubectl",
        "--context",
        "agent-lab",
        "apply",
        "-f",
    ]


def test_a_failed_apply_runs_cleanup_for_what_was_applied():
    applied = []
    cleaned = []

    def run(argv):
        if len(applied) == 1:
            return subprocess.CompletedProcess(argv, 1, "", "forbidden")
        applied.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    with pytest.raises(RuntimeError, match="apply failed"):
        apply_all(
            "agent-lab",
            [
                {"kind": "Pod", "metadata": {"name": "a"}},
                {"kind": "Pod", "metadata": {"name": "b"}},
            ],
            run=run,
            cleanup=cleaned.extend,
        )
    assert cleaned and cleaned[0]["metadata"]["name"] == "a"


def test_cleanup_refuses_a_labelled_namespace_with_another_name():
    assert not may_delete("payments", {LABEL: "run1"})


def test_cleanup_refuses_a_chaos_namespace_without_the_label():
    assert not may_delete("agent-chaos-02-abc", {})
    assert not may_delete("agent-chaos-02-abc", {"other": "x"})
    assert may_delete("agent-chaos-02-abc", {LABEL: "run1"})


def test_polling_waits_until_the_fault_appears():
    seen = iter([{"terminated_reason": "Error"}, {"terminated_reason": "OOMKilled"}])
    out = wait_for(lambda: next(seen), {"terminated_reason": "OOMKilled"}, interval_s=0)
    assert out.ok and out.observed["terminated_reason"] == "OOMKilled"


def test_polling_times_out_with_the_concrete_observation():
    clock = iter([0.0, 0.0, 5.0])
    with pytest.raises(NotManifested) as exc:
        wait_for(
            lambda: {"terminated_reason": "Error"},
            {"terminated_reason": "OOMKilled"},
            timeout_s=1.0,
            interval_s=0,
            clock=lambda: next(clock),
            sleep=lambda s: None,
        )
    assert "OOMKilled" in exc.value.detail and "Error" in exc.value.detail


def test_no_expected_keys_means_no_waiting():
    assert wait_for(lambda: {"a": 1}, {}).ok


def test_staging_one_scenario_leaves_the_others_out():
    """A file holds four scenarios; a run for 03 must not apply 01, 02 and 04."""
    from evolv.chaos import expected, scenarios

    entry = next(e for e in expected() if str(e["id"]) == "03")
    path = next(
        p
        for p in scenarios()
        if any(
            d.get("kind") == "Namespace" and d["metadata"]["name"] == entry["namespace"]
            for d in documents(p)
        )
    )
    with pytest.raises(UnsafeManifest, match="only"):
        stage(path, namespace="agent-chaos-03-run", run_id="r")
    only = stage(path, namespace="agent-chaos-03-run", run_id="r", only="03")
    assert len(only) < len(documents(path)), "the file holds more than one scenario"
    namespaces = {
        (d.get("metadata") or {}).get("namespace") or (d.get("metadata") or {}).get("name")
        for d in only
    }
    assert namespaces == {"agent-chaos-03-run"}, namespaces


def test_staging_an_absent_scenario_is_refused():
    with pytest.raises(UnsafeManifest, match="no objects for"):
        stage(scenarios()[0], namespace="agent-chaos-99-run", run_id="r", only="99")


def test_staging_uppercase_scenario_id_matches_lowercase_namespace():
    from evolv.chaos import scenarios

    path = next(p for p in scenarios() if "d1" in p.name.lower())
    only = stage(path, namespace="agent-chaos-d1-run", run_id="r", only="D1")
    namespaces = {
        (d.get("metadata") or {}).get("namespace") or (d.get("metadata") or {}).get("name")
        for d in only
    }
    assert namespaces == {"agent-chaos-d1-run"}, namespaces
