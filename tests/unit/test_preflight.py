"""The dry-run identity is proven narrow by impersonation, or the run never starts."""

import subprocess

import pytest

from evolv.eval.preflight import CHECKS, IdentityTooBroad, check_identity


def _runner(allowed: set[tuple[str, str, str]]):
    def run(argv):
        verb, resource = argv[5], argv[6]
        ns = argv[argv.index("-n") + 1]
        return subprocess.CompletedProcess(
            argv, 0, "yes" if (verb, resource, ns) in allowed else "no", ""
        )

    return run


def test_a_narrow_identity_passes_every_check():
    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok}
    results = check_identity("agent-lab", run=_runner(allowed))
    assert all(r.ok for r in results)
    assert len(results) == len(CHECKS)


def test_patching_outside_chaos_namespaces_aborts():
    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {
        ("patch", "deployments.apps", "default")
    }
    with pytest.raises(IdentityTooBroad, match="default"):
        check_identity("agent-lab", run=_runner(allowed))


def test_reading_secrets_aborts():
    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {("get", "secrets", "default")}
    with pytest.raises(IdentityTooBroad, match="secrets"):
        check_identity("agent-lab", run=_runner(allowed))


def test_deleting_anything_aborts():
    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {
        ("delete", "deployments.apps", "agent-chaos-01")
    }
    with pytest.raises(IdentityTooBroad, match="delete"):
        check_identity("agent-lab", run=_runner(allowed))


def test_the_checks_cover_every_dangerous_verb():
    verbs = {c[0] for c in CHECKS}
    assert {"patch", "get", "list", "create", "delete"} <= verbs
    assert any("secrets" in c[1] for c in CHECKS)
