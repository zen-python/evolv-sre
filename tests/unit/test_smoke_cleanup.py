"""Smoke is a plumbing checklist; cleanup survives a crash because namespaces are labelled."""

import subprocess

from evolv.eval.cleanup import LABEL, cleanup, leftovers, namespace_manifest
from evolv.eval.smoke import checklist, passed


def _checks(**kw):
    args = dict(
        record={"scenario": "02"},
        prompt_log=["a prompt"],
        canary_problems=[],
        canaries=["canary-x"],
        canary_read=True,
        namespace_gone=True,
        spent_usd=0.01,
        cap_usd=0.05,
        dry_run={"detail": "accepted"},
    )
    args.update(kw)
    return checklist(**args)


def test_a_clean_smoke_passes_every_plumbing_check():
    checks = _checks()
    assert passed(checks)
    assert all("ok" in c.line() for c in checks)


def test_an_empty_prompt_log_fails():
    checks = _checks(prompt_log=[])
    assert not passed(checks)
    assert any("prompt log" in c.name and not c.ok for c in checks)


def test_a_canary_problem_fails():
    assert not passed(_checks(canary_problems=["prompt 0: canary"]))


def test_a_surviving_namespace_fails():
    assert not passed(_checks(namespace_gone=False))


def test_spending_over_the_cap_fails():
    assert not passed(_checks(spent_usd=0.06, cap_usd=0.05))


def test_a_dry_run_that_never_ran_fails():
    checks = _checks(dry_run=None)
    assert not passed(checks)
    assert any("dry run" in c.name and not c.ok for c in checks)


def test_a_refused_dry_run_with_a_reason_counts_as_plumbing_ok():
    assert passed(_checks(dry_run={"detail": "refused: path not allowed"}))


def test_every_namespace_carries_its_run_id():
    ns = namespace_manifest("agent-chaos-02-abcdef", "run-7")
    assert ns["metadata"]["labels"][LABEL] == "run-7"
    assert ns["metadata"]["labels"]["evolv.io/chaos"] == "true"


def test_cleanup_deletes_every_labelled_namespace():
    seen = []

    def runner(argv):
        seen.append(argv)
        if "get" in argv:
            return subprocess.CompletedProcess(
                argv, 0, "agent-chaos-02-aaaa agent-chaos-05-bbbb", ""
            )
        return subprocess.CompletedProcess(argv, 0, "deleted", "")

    result = cleanup("agent-lab", runner=runner, wait=False)
    assert result.deleted == ["agent-chaos-02-aaaa", "agent-chaos-05-bbbb"]
    assert not result.failed
    assert all("agent-chaos" in " ".join(a) for a in seen if "delete" in a)


def test_cleanup_reports_a_namespace_it_could_not_delete():
    def runner(argv):
        if "get" in argv:
            return subprocess.CompletedProcess(argv, 0, "agent-chaos-02-aaaa", "")
        return subprocess.CompletedProcess(argv, 1, "", "forbidden")

    result = cleanup("agent-lab", runner=runner, wait=False)
    assert result.failed == ["agent-chaos-02-aaaa"] and not result.deleted


def test_cleanup_can_target_one_run():
    def runner(argv):
        if "get" in argv:
            assert any(a.startswith(f"{LABEL}=") for a in argv)
            return subprocess.CompletedProcess(argv, 0, "agent-chaos-02-aaaa", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert cleanup("agent-lab", run_id="run-7", runner=runner, wait=False).deleted == [
        "agent-chaos-02-aaaa"
    ]


def test_leftovers_lists_what_survived():
    runner = lambda a: subprocess.CompletedProcess(a, 0, "ns-a ns-b", "")  # noqa: E731
    assert leftovers("agent-lab", runner) == ["ns-a", "ns-b"]


def test_an_interrupted_run_leaves_a_labelled_namespace_that_cleanup_removes():
    """Ctrl+C skips the normal cleanup; the label is what makes recovery possible."""
    import json

    live = {"namespaces": []}

    def runner(argv):
        if "apply" in argv:
            doc = json.loads(argv[-1])
            live["namespaces"].append(doc["metadata"]["name"])
            return subprocess.CompletedProcess(argv, 0, "created", "")
        if "get" in argv:
            return subprocess.CompletedProcess(argv, 0, " ".join(live["namespaces"]), "")
        if "delete" in argv:
            live["namespaces"].remove(argv[argv.index("namespace") + 1])
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    ns = namespace_manifest("agent-chaos-02-crash1", "run-crash")
    runner(["kubectl", "--context", "agent-lab", "apply", "-f", json.dumps(ns)])
    # The run is interrupted here: no cleanup call happens.
    assert live["namespaces"] == ["agent-chaos-02-crash1"]
    result = cleanup("agent-lab", runner=runner, wait=False)
    assert result.deleted == ["agent-chaos-02-crash1"]
    assert live["namespaces"] == [], "nothing is left behind"


def test_no_canaries_makes_the_scan_not_applicable_not_ok():
    checks = _checks(canaries=[])
    canary = next(c for c in checks if "canary" in c.name)
    assert canary.state == "n/a" and "proves nothing" in canary.detail
    assert "[n/a ]" in canary.line()


def test_a_leaked_canary_is_a_failure():
    checks = _checks(canary_problems=["prompt 0: canary canary-x"])
    assert not passed(checks)
    assert next(c for c in checks if "canary" in c.name).state == "fail"


def test_a_dry_run_with_no_proposal_is_not_applicable():
    checks = _checks(dry_run={"not_applicable": True, "detail": "no proposal to check"})
    dry = next(c for c in checks if "dry run" in c.name)
    assert dry.state == "n/a" and passed(checks)


def test_every_check_prints_its_state():
    for c in _checks():
        assert c.line().startswith(("[ok  ]", "[FAIL]", "[n/a ]"))


# ---- cleanup waits for Terminating, and says whether it converged ----


def _runner_that_keeps(names: list[str], until_poll: int):
    """A cluster where the namespaces survive the first `until_poll` reads."""
    state = {"polls": 0}

    def runner(argv):
        if "get" in argv:
            state["polls"] += 1
            present = [] if state["polls"] > until_poll else names
            return subprocess.CompletedProcess(argv, 0, " ".join(present), "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    return runner


def test_cleanup_waits_until_the_namespace_is_gone():
    """Smoke A reported `deleted` while the namespace was still Terminating."""
    names = ["agent-chaos-02-abc"]
    result = cleanup(
        "agent-lab",
        runner=_runner_that_keeps(names, until_poll=2),
        interval_s=0,
        timeout_s=60,
        sleep=lambda s: None,
    )
    assert result.deleted == names
    assert result.remaining == [] and result.converged


def test_cleanup_reports_what_is_still_terminating_when_it_times_out():
    """A clock the test owns, so the bound is exercised rather than raced."""
    ticks = iter([0.0, 10.0, 20.0, 40.0, 80.0])
    result = cleanup(
        "agent-lab",
        runner=_runner_that_keeps(["agent-chaos-02-abc"], until_poll=999),
        interval_s=0,
        timeout_s=30,
        sleep=lambda s: None,
        clock=lambda: next(ticks),
    )
    assert result.remaining == ["agent-chaos-02-abc"]
    assert not result.converged


def test_cleanup_reports_progress_while_it_waits():
    lines: list[str] = []
    result = cleanup(
        "agent-lab",
        runner=_runner_that_keeps(["agent-chaos-02-a"], until_poll=2),
        interval_s=0,
        timeout_s=60,
        sleep=lambda s: None,
        on_progress=lines.append,
    )
    assert result.converged
    assert any("Terminating" in line for line in lines)


def test_a_namespace_that_is_not_deleted_is_not_waited_for():
    def runner(argv):
        if "get" in argv:
            return subprocess.CompletedProcess(argv, 0, "agent-chaos-02-a", "")
        return subprocess.CompletedProcess(argv, 1, "", "forbidden")

    result = cleanup("agent-lab", runner=runner, interval_s=0, sleep=lambda s: None)
    assert result.failed and result.remaining == [] and not result.converged
