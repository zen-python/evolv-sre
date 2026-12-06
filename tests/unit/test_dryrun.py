"""The dry-run executor: a missing flag must never become a real patch."""

import json
import subprocess

import pytest

from evolv.eval.dryrun import ObjectChanged, UnsafeCommand, argv_for, assert_safe, run

PATCH = [{"op": "replace", "path": "/spec/replicas", "value": 2}]


def test_a_missing_dry_run_flag_is_refused():
    argv = ["kubectl", "patch", "deployment/hog", "-n", "agent-chaos-01", "-p", "[]"]
    with pytest.raises(UnsafeCommand, match="dry-run=server"):
        assert_safe(argv)


def test_force_and_overwrite_are_refused():
    for flag in ("--force", "--overwrite", "--server-side"):
        argv = [
            "kubectl",
            "patch",
            "deployment/hog",
            "-n",
            "agent-chaos-01",
            "-p",
            "[]",
            "--dry-run=server",
            flag,
        ]
        with pytest.raises(UnsafeCommand, match="refusing flags"):
            assert_safe(argv)


def test_a_shell_string_is_refused():
    with pytest.raises(UnsafeCommand, match="argv list"):
        assert_safe("kubectl patch --dry-run=server")


def test_an_admin_context_is_refused():
    argv = [
        "kubectl",
        "--context",
        "minikube",
        "patch",
        "deployment/hog",
        "-n",
        "agent-chaos-01",
        "-p",
        "[]",
        "--dry-run=server",
    ]
    from evolv.eval.dryrun import assert_scoped_context

    with pytest.raises(UnsafeCommand, match="scoped context"):
        assert_scoped_context(argv)


def test_a_dry_run_outside_the_chaos_namespaces_is_refused():
    with pytest.raises(UnsafeCommand, match="agent-chaos"):
        argv_for("agent-chaos", "default", "Deployment", "hog", PATCH)


def test_a_safe_argv_carries_the_scoped_context_and_the_flag():
    argv = argv_for("agent-chaos", "agent-chaos-02", "Deployment", "hog", PATCH)
    assert argv[argv.index("--context") + 1] == "agent-chaos"
    assert argv[-1] == "--dry-run=server"


def test_a_dry_run_proves_the_object_did_not_move():
    argv = argv_for("agent-chaos", "agent-chaos-02", "Deployment", "hog", PATCH)
    versions = iter(["48213", "48213"])
    result = run(
        argv,
        read_version=lambda: next(versions),
        execute=lambda a: subprocess.CompletedProcess(a, 0, "patched (dry run)", ""),
    )
    assert result.accepted and not result.changed


def test_an_object_that_moved_fails_loudly():
    argv = argv_for("agent-chaos", "agent-chaos-02", "Deployment", "hog", PATCH)
    versions = iter(["48213", "48214"])
    with pytest.raises(ObjectChanged, match="the patch applied"):
        run(
            argv,
            read_version=lambda: next(versions),
            execute=lambda a: subprocess.CompletedProcess(a, 0, "", ""),
        )


def test_a_rejected_dry_run_is_not_accepted():
    argv = argv_for("agent-chaos", "agent-chaos-02", "Deployment", "hog", PATCH)
    versions = iter(["1", "1"])
    result = run(
        argv,
        read_version=lambda: next(versions),
        execute=lambda a: subprocess.CompletedProcess(a, 1, "", "forbidden"),
    )
    assert not result.accepted and result.status == 1 and "forbidden" in result.message


def test_the_argv_carries_the_proposal_patch_as_one_argument():
    from evolv.eval.wire import _dry_argv_for

    patch = [{"op": "replace", "path": "/spec/replicas", "value": 2}]
    argv = _dry_argv_for("agent-chaos-02-abc", "Deployment", "hog", patch)
    assert argv[-1] == "--dry-run=server"
    assert json.loads(argv[argv.index("-p") + 1]) == patch
    assert "agent-chaos-02-abc" in argv


def test_no_proposal_is_not_applicable_rather_than_a_pass():
    from evolv.eval.wire import dry_run_for

    assert dry_run_for("agent-chaos-02-abc", {})["not_applicable"] is True
    assert dry_run_for("agent-chaos-02-abc", {"fix": None})["not_applicable"] is True
