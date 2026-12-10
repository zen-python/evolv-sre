"""The scanner's two invariants beyond detection: a closed vocabulary, and a budget.

The vocabulary test is the one that would have caught `crash_exit_137`: a class the
taxonomy does not know is a class the RCA gate rejects and the runbook key never matches.
The scale test fixes the number SPEC-v3.1 §258 asks for and does not give: 2,000 pods
must scan well inside the 10 s refresh the screen runs on.
"""

from __future__ import annotations

import time
import tracemalloc

from evolv.graph.triage import TAXONOMY
from evolv.scanner.classify import (
    classify_endpoints,
    classify_event,
    classify_hpa,
    classify_ingress,
    classify_job,
    classify_pdb,
    classify_pod,
    classify_policy,
    classify_quota,
    classify_workload,
)
from evolv.scanner.scan import scan
from evolv.scanner.snapshot import Snapshot

# Measured: 1.5 ms healthy, 22 ms with every pod crashing. The budget is 40x the
# measurement, so a regression is caught and a slow CI machine is not a failure.
SCAN_BUDGET_S = 1.0
PEAK_BUDGET_MB = 64.0
PODS = 2_000
CONTROLLERS = 50

POD_PROBLEMS = [
    ({"reasons": ["ImagePullBackOff"]}, "image_pull"),
    ({"reasons": ["ErrImagePull"]}, "image_pull"),
    ({"reasons": ["CreateContainerConfigError"]}, "config_missing_reference"),
    ({"reasons": ["CrashLoopBackOff"], "last_termination": {"exitCode": 1}}, "crash_exit"),
    (
        {"reasons": ["CrashLoopBackOff"], "last_termination": {"reason": "OOMKilled"}},
        "crash_oom",
    ),
    ({"phase": "Pending"}, "scheduling_resources"),
    ({"phase": "Running", "ready": False}, "probe"),
]


def _pod(**overrides):
    pod = {"name": "p", "phase": "Running", "ready": True, "reasons": [], "claims": []}
    pod.update(overrides)
    return pod


def test_every_class_the_classifier_emits_is_in_the_taxonomy():
    """The closed vocabulary is what the RCA gate checks against; nothing may escape it."""
    emitted: set[str] = set()
    for overrides, _ in POD_PROBLEMS:
        match = classify_pod(_pod(**overrides), Snapshot(namespace="ns"))
        assert match is not None, overrides
        emitted.add(match.issue)
    pending_claim = Snapshot(namespace="ns", pvcs=[{"name": "data", "phase": "Pending"}])
    match = classify_pod(_pod(phase="Pending", claims=["data"]), pending_claim)
    assert match is not None
    emitted.add(match.issue)
    emitted.add(classify_event({"reason": "FailedScheduling"}).issue)
    emitted.add(classify_event({"reason": "ProgressDeadlineExceeded"}).issue)
    emitted.add(classify_event({"reason": "FailedCreate"}).issue)
    emitted.add(classify_endpoints({"name": "web", "empty": True}).issue)
    emitted.add(classify_quota({"name": "q", "exhausted": True}).issue)
    emitted.add(classify_policy({"name": "deny", "types": ["Ingress"], "ingress_rules": 0}).issue)
    emitted.add(classify_workload({"name": "web", "replicas": 2, "ready": 1}, "Deployment").issue)
    emitted.add(
        classify_ingress(
            {"name": "web", "backends": [{"name": "web", "port": 8080}]},
            Snapshot(namespace="ns", services=[{"name": "web", "ports": [{"port": 80}]}]),
        ).issue
    )
    emitted.add(
        classify_hpa(
            {
                "name": "web",
                "conditions": [
                    {
                        "type": "ScalingActive",
                        "status": "False",
                        "reason": "FailedGetResourceMetric",
                    }
                ],
            }
        ).issue
    )
    emitted.add(
        classify_job(
            {"name": "j", "conditions": [{"type": "Failed", "reason": "BackoffLimitExceeded"}]}
        ).issue
    )
    emitted.add(classify_pdb({"name": "p", "allowed": 0, "current": 0, "desired": 1}).issue)
    assert emitted <= set(TAXONOMY), f"not in the taxonomy: {sorted(emitted - set(TAXONOMY))}"


def test_a_crash_loop_keeps_its_exit_code_in_the_signature_not_the_class():
    match = classify_pod(
        _pod(reasons=["CrashLoopBackOff"], last_termination={"exitCode": 137}),
        Snapshot(namespace="ns"),
    )
    assert match.issue == "crash_exit" and "137" in match.reason


def _big_snapshot(crashing: bool) -> Snapshot:
    replicasets, deployments, pods = [], [], []
    for d in range(CONTROLLERS):
        name = f"web-{d:03d}"
        replicasets.append(
            {
                "name": f"{name}-6f9c",
                "uid": f"uid-rs-{d}",
                "owner": {"kind": "Deployment", "name": name, "uid": f"uid-dep-{d}"},
            }
        )
        deployments.append(
            {"name": name, "uid": f"uid-dep-{d}", "replicas": 40, "ready": 40, "conditions": []}
        )
    for i in range(PODS):
        d = i % CONTROLLERS
        pod = {
            "name": f"web-{d:03d}-6f9c-{i:05d}",
            "uid": f"uid-pod-{i}",
            "phase": "Running",
            "ready": True,
            "reasons": [],
            "claims": [],
            "started": "2026-03-01T00:00:00Z",
            "owner": {"kind": "ReplicaSet", "name": f"web-{d:03d}-6f9c", "uid": f"uid-rs-{d}"},
        }
        if crashing:
            pod |= {
                "ready": False,
                "reasons": ["CrashLoopBackOff"],
                "last_termination": {"reason": "OOMKilled"},
            }
        pods.append(pod)
    return Snapshot(namespace="big", pods=pods, replicasets=replicasets, deployments=deployments)


def _timed_scan(snap: Snapshot) -> tuple[list, float, float]:
    tracemalloc.start()
    start = time.perf_counter()
    findings = scan(snap, "fp")
    elapsed = time.perf_counter() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return findings, elapsed, peak / 1e6


def test_two_thousand_healthy_pods_scan_inside_the_refresh_budget():
    findings, elapsed, peak = _timed_scan(_big_snapshot(crashing=False))
    assert findings == [], "a healthy cluster must not produce a finding"
    assert elapsed < SCAN_BUDGET_S, f"{elapsed:.3f}s for {PODS} pods"
    assert peak < PEAK_BUDGET_MB, f"{peak:.1f}MB peak"


def test_two_thousand_crashing_pods_are_fifty_findings_not_two_thousand():
    findings, elapsed, peak = _timed_scan(_big_snapshot(crashing=True))
    assert len(findings) == CONTROLLERS, "grouped by controller, not by pod"
    assert all(f.count == PODS // CONTROLLERS for f in findings)
    assert elapsed < SCAN_BUDGET_S, f"{elapsed:.3f}s for {PODS} pods"
    assert peak < PEAK_BUDGET_MB, f"{peak:.1f}MB peak"


def test_a_second_scan_of_the_same_cluster_is_stable():
    snap = _big_snapshot(crashing=True)
    first = [(f.id, f.count) for f in scan(snap, "fp")]
    second = [(f.id, f.count) for f in scan(snap, "fp")]
    assert first == second
