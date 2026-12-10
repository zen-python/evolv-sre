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
    from evolv.eval.preflight import DRYRUN_NAMESPACE

    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {
        ("delete", "deployments.apps", DRYRUN_NAMESPACE)
    }
    with pytest.raises(IdentityTooBroad, match="delete"):
        check_identity("agent-lab", run=_runner(allowed))


def test_the_checks_cover_every_dangerous_verb():
    verbs = {c[0] for c in CHECKS}
    assert {"patch", "get", "list", "create", "delete"} <= verbs
    assert any("secrets" in c[1] for c in CHECKS)


def test_a_widened_role_fails_preflight_where_the_grant_is():
    """A create granted in the dryrun namespace must be caught there.

    The denials used to be asked in a namespace with no binding, where they were denied
    for the wrong reason and would have passed even if the role were widened.
    """
    from evolv.eval.preflight import DRYRUN_NAMESPACE

    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {
        ("create", "deployments.apps", DRYRUN_NAMESPACE)
    }
    with pytest.raises(IdentityTooBroad, match=r"create deployments\.apps"):
        check_identity("agent-lab", run=_runner(allowed))


def test_a_secret_read_granted_where_the_binding_is_fails_preflight():
    from evolv.eval.preflight import DRYRUN_NAMESPACE

    allowed = {(v, r, n) for v, r, n, ok in CHECKS if ok} | {("list", "secrets", DRYRUN_NAMESPACE)}
    with pytest.raises(IdentityTooBroad, match="secrets"):
        check_identity("agent-lab", run=_runner(allowed))


def test_every_denial_is_asked_where_a_binding_exists():
    from evolv.eval.preflight import DRYRUN_NAMESPACE

    for verb, resource, ns, ok in CHECKS:
        if not ok and verb in ("create", "delete"):
            assert ns == DRYRUN_NAMESPACE, (verb, resource, ns)
