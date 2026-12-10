"""The per-run RoleBinding: one subject, one role, one namespace, and gone after cleanup."""

import subprocess

import pytest

from evolv.eval.cleanup import leftovers
from evolv.eval.preflight import IdentityTooBroad, check_run_binding
from evolv.eval.stage import (
    DRYRUN_NAMESPACE,
    DRYRUN_SA,
    PATCHER_ROLE,
    UnsafeManifest,
    check_binding,
    role_binding,
)


def test_the_binding_is_exactly_one_subject_one_role_one_namespace():
    b = role_binding("agent-chaos-02-abcdef")
    assert b["kind"] == "RoleBinding"
    assert b["metadata"]["namespace"] == "agent-chaos-02-abcdef"
    assert b["roleRef"] == {
        "apiGroup": "rbac.authorization.k8s.io",
        "kind": "ClusterRole",
        "name": PATCHER_ROLE,
    }
    assert b["subjects"] == [
        {"kind": "ServiceAccount", "name": DRYRUN_SA, "namespace": DRYRUN_NAMESPACE}
    ]
    assert b["metadata"]["labels"]["evolv.io/chaos"] == "true"


@pytest.mark.parametrize("ns", ["default", "agent-chaos-dryrun", "kube-system"])
def test_a_binding_outside_a_run_namespace_is_refused(ns):
    with pytest.raises(UnsafeManifest, match="may not be made for"):
        role_binding(ns)


def test_a_binding_with_another_subject_is_refused():
    b = role_binding("agent-chaos-02-x")
    b["subjects"] = [{"kind": "ServiceAccount", "name": "admin", "namespace": "default"}]
    with pytest.raises(UnsafeManifest, match="may only name"):
        check_binding(b)


def test_a_binding_with_another_role_is_refused():
    b = role_binding("agent-chaos-02-x")
    b["roleRef"]["name"] = "cluster-admin"
    with pytest.raises(UnsafeManifest, match="may only reference"):
        check_binding(b)


def test_a_binding_in_another_namespace_is_refused():
    b = role_binding("agent-chaos-02-x")
    b["metadata"]["namespace"] = "default"
    with pytest.raises(UnsafeManifest, match="may not target"):
        check_binding(b)


def _runner(answers: dict[tuple[str, str, str], bool]):
    def run(argv):
        verb, resource = argv[5], argv[6]
        ns = argv[argv.index("-n") + 1]
        return subprocess.CompletedProcess(
            argv, 0, "yes" if answers.get((verb, resource, ns)) else "no", ""
        )

    return run


def test_the_post_bind_check_passes_when_the_grant_is_exactly_right():
    ns = "agent-chaos-02-abcdef"
    checks = check_run_binding(
        "agent-lab",
        ns,
        run=_runner(
            {
                ("patch", "deployments.apps", ns): True,
                ("patch", "deployments.apps", "default"): False,
                ("get", "secrets", ns): False,
            }
        ),
    )
    assert all(c.ok for c in checks)


def test_the_post_bind_check_aborts_when_the_grant_did_not_take():
    with pytest.raises(IdentityTooBroad, match="run binding"):
        check_run_binding("agent-lab", "agent-chaos-02-x", run=_runner({}))


def test_the_post_bind_check_aborts_when_the_grant_is_broader_than_asked():
    ns = "agent-chaos-02-x"
    with pytest.raises(IdentityTooBroad, match="secrets"):
        check_run_binding(
            "agent-lab",
            ns,
            run=_runner(
                {
                    ("patch", "deployments.apps", ns): True,
                    ("get", "secrets", ns): True,
                }
            ),
        )


def test_cleanup_removes_the_namespace_and_its_binding_together():
    """A RoleBinding lives in its namespace: deleting the namespace deletes the grant."""
    live: dict[str, list[str]] = {}

    def runner(argv):
        if "get" in argv:
            return subprocess.CompletedProcess(argv, 0, " ".join(live.get("ns", [])), "")
        if "delete" in argv:
            name = argv[argv.index("namespace") + 1]
            live["ns"].remove(name)
            live.pop(f"rb:{name}", None)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    ns = "agent-chaos-02-x"
    live["ns"] = [ns]
    live[f"rb:{ns}"] = [f"{ns}/evolv-dryrun"]
    from evolv.eval.cleanup import cleanup

    cleanup("agent-lab", runner=runner)
    assert not any(k.startswith("rb:") for k in live), "no binding survives its namespace"
    assert leftovers("agent-lab", runner=runner) == []


def test_the_dryrun_namespace_is_the_one_persistent_grant():
    """It carries the bootstrap binding and no run label, so --list does not report it."""
    runner = lambda a: subprocess.CompletedProcess(a, 0, "", "")  # noqa: E731
    assert leftovers("agent-lab", runner=runner) == []
    assert DRYRUN_NAMESPACE == "agent-chaos-dryrun"


def test_the_patcher_role_is_one_api_group_per_rule():
    """A cross product of groups makes `can-i` list resources that do not exist."""
    import pathlib

    import yaml

    path = pathlib.Path(__file__).parents[2] / "deploy" / "rbac" / "chaos-scoped.yaml"
    docs = [d for d in yaml.safe_load_all(path.read_text()) if d]
    role = next(d for d in docs if d["kind"] == "ClusterRole")
    for rule in role["rules"]:
        assert len(rule["apiGroups"]) == 1, rule["apiGroups"]
        assert set(rule["verbs"]) <= {"get", "patch"}, rule["verbs"]
        assert "secrets" not in rule["resources"]
        assert "*" not in rule["resources"]
    covered = {r for rule in role["rules"] for r in rule["resources"]}
    assert {"pods", "deployments", "services"} <= covered


def test_the_reader_role_is_get_and_list_only():
    """The agent's identity must never gain a write, an exec or a Secret read."""
    import pathlib

    import yaml

    path = pathlib.Path(__file__).parents[2] / "deploy" / "rbac" / "reader.yaml"
    docs = [d for d in yaml.safe_load_all(path.read_text()) if d]
    role = next(d for d in docs if d["kind"] == "ClusterRole")
    for rule in role["rules"]:
        assert set(rule["verbs"]) <= {"get", "list"}, rule["verbs"]
        assert "watch" not in rule["verbs"], rule
        resources = rule["resources"]
        assert "secrets" not in resources, "the agent identity must not read Secrets"
        assert not any(r.endswith("/exec") or r.endswith("/attach") for r in resources), resources
    binding = next(d for d in docs if d["kind"] == "ClusterRoleBinding")
    assert binding["subjects"] == [
        {"kind": "ServiceAccount", "name": "evolv-sa", "namespace": "evolv"}
    ]


def test_the_reader_preflight_catches_a_writable_identity():
    from evolv.eval.preflight import READER_CHECKS, IdentityTooBroad, check_reader

    def runner(argv):
        verb, resource = argv[5], argv[6]
        ns = argv[argv.index("-n") + 1]
        allowed = {(v, r, n) for v, r, n, ok in READER_CHECKS if ok}
        return subprocess.CompletedProcess(
            argv, 0, "yes" if (verb, resource, ns) in allowed else "no", ""
        )

    assert all(c.ok for c in check_reader("agent-lab", run=runner))

    def widened(argv):
        return subprocess.CompletedProcess(argv, 0, "yes", "")

    with pytest.raises(IdentityTooBroad, match="secrets"):
        check_reader("agent-lab", run=widened)
