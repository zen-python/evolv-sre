"""The edges a triage board is judged on: inert text, no false positives, stable rows.

Every test here exists because of a specific way a board becomes untrustworthy: a detail
that renders as something else, a row for a workload that is fine, a row that jumps when
the count changes, a class that silently changed, or a pod attributed to nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from evolv.scanner.classify import (
    STARTUP_GRACE_S,
    TERMINATING_GRACE_S,
    Windows,
    first,
)
from evolv.scanner.scan import sanitize, scan
from evolv.scanner.snapshot import Snapshot

NOW = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
CLUSTER = "fp"


def pod(
    name="web-abc",
    *,
    phase="Running",
    ready=True,
    started="2026-03-01T00:00:00Z",
    deleting=None,
    owner=None,
    reasons=None,
    claims=None,
    uid=None,
    scheduled=True,
    initialized=True,
    init_state="",
):
    return {
        "name": name,
        "uid": uid or f"uid-{name}",
        "phase": phase,
        "ready": ready,
        "started": started,
        "deleting": deleting,
        "owner": owner,
        "reasons": reasons or [],
        "claims": claims or [],
        "scheduled": scheduled,
        "initialized": initialized,
        "init_state": init_state,
        "last_termination": None,
    }


def snapshot(**overrides) -> Snapshot:
    return Snapshot(namespace="ns", now=NOW, **overrides)


# ---- inert text -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("boom\x1b[31mred\x1b[0m", "boomred"),
        ("\x1b]0;set title\x07tail", "tail"),
        ("[bold]hello[/bold]", "(bold)hello(/bold)"),
        ("a\u202eb", "ab"),
        ("a\u202dbidi", "abidi"),
        ("ok\x00\x07 done", "ok done"),
        ("tab\tseparated", "tab separated"),
        ("x" * 200, "x" * 80),
        ("\x1b[2J\x1b[Hcleared", "cleared"),
    ],
)
def test_a_detail_comes_out_inert(raw, expected):
    assert sanitize(raw) == expected


def test_a_detail_is_one_line_even_with_embedded_newlines():
    assert sanitize("line one\nline two\r\n") == "line one line two"


def test_an_untrusted_detail_reaches_a_finding_already_inert():
    """The sanitizer is applied where the finding is built, not by whoever renders it."""
    snap = snapshot(
        events=[{"reason": "FailedScheduling", "message": "\x1b[31m[bold]no node\x1b[0m"}],
    )
    findings = scan(snap, CLUSTER)
    assert findings
    assert "\x1b" not in findings[0].detail and "[" not in findings[0].detail


# ---- no false positives ---------------------------------------------------


def test_a_completed_job_is_not_a_finding():
    snap = snapshot(
        jobs=[
            {
                "name": "migrate",
                "failed": 0,
                "succeeded": 1,
                "conditions": [{"type": "Complete", "reason": "Completed"}],
            }
        ]
    )
    assert scan(snap, CLUSTER) == []


def test_a_deployment_scaled_to_zero_is_not_a_finding():
    snap = snapshot(
        deployments=[{"name": "web", "replicas": 0, "ready": 0, "conditions": []}],
        pods=[],
    )
    assert scan(snap, CLUSTER) == []


def test_a_suspended_cronjob_is_not_a_finding():
    snap = snapshot(cronjobs=[{"name": "nightly", "suspended": True, "last_schedule": None}])
    assert scan(snap, CLUSTER) == []


def test_a_rolling_update_in_progress_is_not_a_finding():
    """Two of three ready during a rollout is normal: Progressing is True."""
    snap = snapshot(
        deployments=[
            {
                "name": "web",
                "replicas": 3,
                "ready": 2,
                "conditions": [
                    {"type": "Progressing", "status": "True", "reason": "ReplicaSetUpdated"}
                ],
            }
        ],
        pods=[
            pod("web-1"),
            pod("web-2"),
            pod("web-3", ready=False, started="2026-03-01T11:59:30Z"),
        ],
    )
    assert scan(snap, CLUSTER) == []


def test_a_pod_inside_its_startup_grace_is_not_a_finding():
    snap = snapshot(pods=[pod("web-new", ready=False, started="2026-03-01T11:59:30Z")])
    assert scan(snap, CLUSTER) == [], "30s after start is still starting"


def test_the_same_pod_past_its_grace_is_a_finding():
    snap = snapshot(pods=[pod("web-old", ready=False, started="2026-03-01T11:00:00Z")])
    findings = scan(snap, CLUSTER)
    assert [f.issue for f in findings] == ["probe"]


def test_a_briefly_terminating_pod_is_not_a_finding():
    snap = snapshot(
        pods=[
            pod(
                "web-gone",
                ready=False,
                deleting="2026-03-01T11:59:30Z",
                started="2026-03-01T10:00:00Z",
            )
        ]
    )
    assert scan(snap, CLUSTER) == []


def test_a_pod_stuck_terminating_is_a_finding():
    """Past the grace it is a stuck finalizer, not a rollout."""
    snap = snapshot(
        pods=[
            pod(
                "web-stuck",
                ready=False,
                deleting="2026-03-01T10:00:00Z",
                started="2026-03-01T09:00:00Z",
            )
        ]
    )
    assert [f.issue for f in scan(snap, CLUSTER)] == ["probe"]


def test_a_deny_policy_is_a_hint_never_a_fault():
    snap = snapshot(
        networkpolicies=[{"name": "default-deny", "types": ["Ingress"], "ingress_rules": 0}]
    )
    findings = scan(snap, CLUSTER)
    assert len(findings) == 1
    hint = findings[0]
    assert hint.unverified is True
    assert hint.severity == "WARN", "a hint is never CRIT"
    assert hint.issue == "network_policy"


def test_a_hint_is_not_offered_beside_a_real_fault():
    snap = snapshot(
        pods=[pod("web", ready=False, started="2026-03-01T10:00:00Z")],
        networkpolicies=[{"name": "default-deny", "types": ["Ingress"], "ingress_rules": 0}],
    )
    issues = {f.issue for f in scan(snap, CLUSTER)}
    assert "network_policy" not in issues, "the workload's own finding is what to look at"
    assert "probe" in issues


def test_a_hint_never_changes_the_diagnosis():
    snap = snapshot(
        networkpolicies=[{"name": "default-deny", "types": ["Ingress"], "ingress_rules": 0}]
    )
    assert first(snap) == ("Workload", "Healthy", "healthy")


# ---- stable ids -----------------------------------------------------------


def _owned(name, uid="ud"):
    return {"kind": "Deployment", "name": name, "uid": uid}


def test_an_id_ignores_count_age_and_detail():
    """The row must not jump when a replica count or a message changes."""
    one = scan(
        snapshot(
            pods=[pod("web-1", ready=False, started="2026-03-01T10:00:00Z", owner=_owned("web"))]
        ),
        CLUSTER,
    )
    many = scan(
        snapshot(
            pods=[
                pod("web-1", ready=False, started="2026-03-01T10:00:00Z", owner=_owned("web")),
                pod("web-2", ready=False, started="2026-03-01T10:05:00Z", owner=_owned("web")),
            ]
        ),
        CLUSTER,
    )
    assert one[0].count == 1 and many[0].count == 2
    assert one[0].id == many[0].id


def test_an_id_changes_with_the_issue_or_the_uid_or_the_cluster():
    def ids(owner_uid="ud", issue_pod=None, cluster=CLUSTER):
        pod_ = issue_pod or pod(
            "web-1", ready=False, started="2026-03-01T10:00:00Z", owner=_owned("web", owner_uid)
        )
        return {f.id for f in scan(snapshot(pods=[pod_]), cluster)}

    base = ids()
    assert base == ids(), "the same cluster and object give the same id"
    assert base != ids(owner_uid="other-uid"), "a different object changes the id"
    assert base != ids(cluster="other-cluster"), "a different cluster changes the id"
    crash = pod("web-1", reasons=["CrashLoopBackOff"], owner=_owned("web"))
    assert base != ids(issue_pod=crash), "a different issue changes the id"


# ---- grouping -------------------------------------------------------------


def test_a_pod_with_no_owner_is_its_own_row():
    findings = scan(
        snapshot(pods=[pod("lonely", ready=False, started="2026-03-01T10:00:00Z")]), CLUSTER
    )
    assert len(findings) == 1
    assert findings[0].workload.kind == "Pod" and findings[0].workload.name == "lonely"


def test_a_cronjob_owned_pod_groups_to_the_cronjob():
    """Pod -> Job -> CronJob, which is the chain a batch failure has to be read through."""
    job = {
        "name": "nightly-29000000",
        "uid": "uid-job",
        "owner": {"kind": "CronJob", "name": "nightly", "uid": "uid-cron"},
    }
    snap = snapshot(
        jobs=[job],
        pods=[
            pod(
                "nightly-29000000-x7k2",
                ready=False,
                owner={"kind": "Job", "name": "nightly-29000000", "uid": "uid-job"},
                reasons=["CrashLoopBackOff"],
            )
        ],
    )
    findings = scan(snap, CLUSTER)
    crash = next(f for f in findings if f.issue == "crash_exit")
    assert (crash.workload.kind, crash.workload.name) == ("CronJob", "nightly")


def test_a_job_without_a_cronjob_owner_groups_to_the_job():
    snap = snapshot(
        pods=[
            pod(
                "once-x",
                reasons=["CrashLoopBackOff"],
                owner={"kind": "Job", "name": "once", "uid": "uid-once"},
            )
        ],
        jobs=[],
    )
    crash = next(f for f in scan(snap, CLUSTER) if f.issue == "crash_exit")
    assert (crash.workload.kind, crash.workload.name) == ("Job", "once")


def test_two_controllers_never_share_a_row():
    snap = snapshot(
        pods=[
            pod(
                "a-1",
                reasons=["CrashLoopBackOff"],
                owner={"kind": "Deployment", "name": "a", "uid": "ua"},
            ),
            pod(
                "b-1",
                reasons=["CrashLoopBackOff"],
                owner={"kind": "Deployment", "name": "b", "uid": "ub"},
            ),
        ]
    )
    rows = {f.workload.name for f in scan(snap, CLUSTER) if f.issue == "crash_exit"}
    assert rows == {"a", "b"}


# ---- precedence -----------------------------------------------------------


def _legacy_classify(snap: Snapshot) -> tuple[str, str, str]:
    """The classifier as it stood before UX-3, kept here to compare against.

    It is a copy on purpose: the point is to detect that the shared classifier changed
    behaviour, so it cannot be the same code.
    """
    for p in snap.pods:
        for reason in p["reasons"]:
            if reason in ("ImagePullBackOff", "ErrImagePull", "InvalidImageName"):
                return "Pod", reason, "image_pull"
            if reason in ("CreateContainerConfigError", "CreateContainerError"):
                return "Pod", reason, "config_missing_reference"
            if reason == "CrashLoopBackOff":
                lt = p.get("last_termination") or {}
                if lt.get("reason") == "OOMKilled":
                    return "Pod", "OOMKilled", "crash_oom"
                return "Pod", "CrashLoopBackOff", f"crash_exit_{lt.get('exitCode')}"
        if p["phase"] == "Pending":
            return "Pod", "Pending", "scheduling"
        if p["phase"] == "Running" and not p["ready"]:
            return "Pod", "NotReady", "probe"
    for ev in snap.events:
        reason = ev.get("reason") or ""
        if reason in ("FailedScheduling", "ProgressDeadlineExceeded", "FailedCreate"):
            return (
                "Event",
                reason,
                {
                    "FailedScheduling": "scheduling",
                    "ProgressDeadlineExceeded": "rollout_stuck",
                    "FailedCreate": "quota",
                }[reason],
            )
    for ep in snap.endpoints:
        if ep.get("empty"):
            return "Endpoints", "Empty", "network_selector"
    for q in snap.quotas:
        if q.get("exhausted"):
            return "ResourceQuota", "Exhausted", "quota"
    return "Workload", "Healthy", "healthy"


# The differences this change intends, each with the reason it is a difference.
INTENDED = {
    ("Pod", "Pending", "scheduling"): "scheduling is not in the taxonomy",
    ("Pod", "Pending", "scheduling_pvc"): "an unbound claim is a storage fault",
    ("Event", "FailedScheduling", "scheduling"): "the same missing class, from an event",
    ("Pod", "CrashLoopBackOff", "crash_exit_None"): "crash_exit_<code> was outside the taxonomy",
}


@pytest.mark.parametrize(
    "snap",
    [
        snapshot(pods=[pod("a", reasons=["ImagePullBackOff"])]),
        snapshot(
            pods=[
                pod(
                    "a",
                    reasons=["CrashLoopBackOff"],
                    owner={"kind": "Deployment", "name": "w", "uid": "u"},
                )
            ]
        ),
        snapshot(pods=[pod("a", phase="Pending", scheduled=False)]),
        snapshot(
            pods=[pod("a", phase="Pending", scheduled=False, claims=["data"])],
            pvcs=[{"name": "data", "phase": "Pending"}],
        ),
        snapshot(pods=[pod("a", ready=False, started="2026-03-01T10:00:00Z")]),
        snapshot(events=[{"reason": "FailedScheduling", "message": "no node"}]),
        snapshot(endpoints=[{"name": "web", "empty": True}]),
        snapshot(quotas=[{"name": "q", "exhausted": True}]),
        snapshot(),
    ],
)
def test_first_matches_the_previous_classifier_except_where_intended(snap):
    before = _legacy_classify(snap)
    after = first(snap)
    if before == after:
        return
    if before in INTENDED:
        return
    pytest.fail(f"unintended change: {before} -> {after}")


def test_the_intended_differences_are_the_documented_ones():
    """A difference nobody wrote down is a difference nobody reviewed."""
    pending = snapshot(pods=[pod("a", phase="Pending", scheduled=False)])
    assert _legacy_classify(pending) == ("Pod", "Pending", "scheduling")
    assert first(pending) == ("Pod", "Pending", "scheduling_resources")
    pvc = snapshot(
        pods=[pod("a", phase="Pending", scheduled=False, claims=["data"])],
        pvcs=[{"name": "data", "phase": "Pending"}],
    )
    assert _legacy_classify(pvc) == ("Pod", "Pending", "scheduling")
    assert first(pvc) == ("Pod", "Pending", "scheduling_pvc")


# ---- the windows are policy, with boundaries ------------------------------


def _at(seconds_ago: int, **overrides):
    started = (NOW - timedelta(seconds=seconds_ago)).isoformat()
    return pod(**{"started": started, "ready": False, **overrides})


def test_a_pod_one_second_inside_the_startup_grace_is_not_a_finding():
    assert scan(snapshot(pods=[_at(STARTUP_GRACE_S - 1)]), CLUSTER) == []


def test_a_pod_exactly_at_the_startup_grace_is_a_finding():
    """The window is half-open, `[0, grace)`: at the grace the pod has had its time.

    Both windows follow the same rule, which is why they are tested together.
    """
    found = scan(snapshot(pods=[_at(STARTUP_GRACE_S)]), CLUSTER)
    assert [f.issue for f in found] == ["probe"]


def test_a_pod_exactly_at_the_terminating_grace_is_a_finding():
    deleting = (NOW - timedelta(seconds=TERMINATING_GRACE_S)).isoformat()
    found = scan(snapshot(pods=[_at(3600, deleting=deleting)]), CLUSTER)
    assert [f.issue for f in found] == ["probe"]


def test_a_pod_one_second_inside_the_terminating_grace_is_not():
    deleting = (NOW - timedelta(seconds=TERMINATING_GRACE_S - 1)).isoformat()
    assert scan(snapshot(pods=[_at(3600, deleting=deleting)]), CLUSTER) == []


def test_a_wider_window_from_policy_suppresses_a_finding_the_default_would_raise():
    """A slow cluster says so in policy, and the board judges by it."""
    snap = snapshot(pods=[_at(200)])
    assert [f.issue for f in scan(snap, CLUSTER)] == ["probe"]
    wider = Windows(startup_grace_s=300, terminating_grace_s=60)
    assert scan(snap, CLUSTER, wider) == []


def test_a_narrower_window_from_policy_raises_a_finding_the_default_would_hold():
    snap = snapshot(pods=[_at(30)])
    assert scan(snap, CLUSTER) == []
    tighter = Windows(startup_grace_s=10, terminating_grace_s=60)
    assert [f.issue for f in scan(snap, CLUSTER, tighter)] == ["probe"]


def test_the_windows_are_described_for_the_footer():
    assert Windows().describe() == "grace 120s · terminating 60s"
    assert Windows(300, 90).describe() == "grace 300s · terminating 90s"


def test_policy_supplies_the_windows_and_defaults_when_it_does_not():
    from evolv.policy import parse_policy

    default = parse_policy(None).for_context("any")
    assert (default.startup_grace_s, default.terminating_grace_s) == (
        STARTUP_GRACE_S,
        TERMINATING_GRACE_S,
    )
    tuned = parse_policy(
        {"clusters": [{"match": {"context": "slow"}, "startup_grace_s": 600}]}
    ).for_context("slow")
    assert tuned.startup_grace_s == 600 and tuned.terminating_grace_s == TERMINATING_GRACE_S


def test_the_triage_footer_shows_the_windows_it_judges_by(agent_home):
    """A threshold nobody can see is a threshold nobody can argue with."""
    import asyncio

    from textual.widgets import Static

    from evolv.tui.app import AgentApp

    agent_home.mkdir(parents=True, exist_ok=True)
    (agent_home / "policy.yaml").write_text(
        "clusters:\n  - match: {context: slow}\n    startup_grace_s: 600\n    terminating_grace_s: 90\n"
    )

    class _Session:
        context = "slow"

    app = AgentApp(context="slow")
    app.session = _Session()
    app.cluster_fp = "fp"
    app.current_thread = None

    async def render() -> str:
        async with app.run_test() as pilot:
            app._render_cluster()
            await pilot.pause()
            return str(app.query_one("#cluster", Static).content)

    assert "grace 600s · terminating 90s" in asyncio.run(render())


# ---- scheduling needs an unscheduled pod --------------------------------


def test_a_scheduled_pod_past_grace_in_container_creating_is_not_a_scheduling_fault():
    """PodScheduled is the line: placed on a node means the scheduler did its job.

    28's first recording produced `scheduling_resources` for exactly this: a pod that had
    been placed and was still creating. The scheduler was never the fault.
    """
    stuck = _at(600, phase="Pending", scheduled=True)
    issues = {f.issue for f in scan(snapshot(pods=[stuck]), CLUSTER)}
    assert "scheduling_resources" not in issues, issues
    assert "scheduling_pvc" not in issues, issues


def test_an_unscheduled_pod_is_a_scheduling_fault():
    pending = _at(60, phase="Pending", scheduled=False)
    assert [f.issue for f in scan(snapshot(pods=[pending]), CLUSTER)] == ["scheduling_resources"]


def test_an_unscheduled_pod_with_an_unbound_claim_is_a_storage_fault():
    pending = _at(60, phase="Pending", scheduled=False, claims=["data"])
    snap = snapshot(pods=[pending], pvcs=[{"name": "data", "phase": "Pending"}])
    assert [f.issue for f in scan(snap, CLUSTER)] == ["scheduling_pvc"]


def test_a_stuck_init_container_is_its_own_fault():
    """Init containers have their own status list, so a scanner reading only
    containerStatuses cannot see a pod that never became Initialized."""
    pod_ = _at(600, phase="Pending", scheduled=True, initialized=False, init_state="running")
    assert [f.issue for f in scan(snapshot(pods=[pod_]), CLUSTER)] == ["init_stuck"]


def test_an_initialized_pod_is_not_an_init_fault():
    pod_ = pod("web", initialized=True, init_state="terminated")
    assert scan(snapshot(pods=[pod_]), CLUSTER) == []
