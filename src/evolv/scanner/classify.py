"""What is wrong, one rule per object, in one place.

The scanner wants every match; `triage_snapshot` wants the worst one. Both call these
rules, so what the screen shows and what the agent diagnoses cannot disagree — which is
the invariant SPEC-v3.1 §2.1 asks for, and the reason this is not two classifiers.

Order is the contract. The rules run in the order the diagnosis has always used — pods,
then events, then endpoints, then quotas — and the rules this change adds come last, so
`first()` returns exactly what the previous classifier returned for those cases.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from evolv.scanner.snapshot import Snapshot

IMAGE_PULL = ("ImagePullBackOff", "ErrImagePull", "InvalidImageName")
CONFIG = ("CreateContainerConfigError", "CreateContainerError")
SCHEDULING_EVENTS = {
    "FailedScheduling": "scheduling_resources",
    "ProgressDeadlineExceeded": "rollout_stuck",
    "FailedCreate": "quota",
}


@dataclass
class Match:
    """One finding's worth of evidence: what kind of object, which, and what is wrong."""

    kind: str
    reason: str
    issue: str
    detail: str = ""
    subject: str = ""
    ready_replicas: int | None = None
    # The object the match came from, so a scan can group pods to their controller.
    obj: dict = field(default_factory=dict)


def classify_pod(pod: dict, snap: Snapshot) -> Match | None:
    """The first thing wrong with one pod, in the order a human would look."""
    name = pod.get("name") or ""
    for reason in pod.get("reasons") or []:
        if reason in IMAGE_PULL:
            return Match("Pod", reason, "image_pull", f"{reason}", subject=name, obj=pod)
        if reason in CONFIG:
            return Match("Pod", reason, "config_missing_reference", reason, subject=name, obj=pod)
        if reason == "CrashLoopBackOff":
            last = pod.get("last_termination") or {}
            if last.get("reason") == "OOMKilled":
                return Match("Pod", "OOMKilled", "crash_oom", "OOMKilled", subject=name, obj=pod)
            code = last.get("exitCode")
            # The issue stays a taxonomy class; the exit code rides in the reason, so the
            # signature still tells exit 1 from exit 137 without inventing `crash_exit_1`.
            reason_text = (
                f"CrashLoopBackOff (exit {code})" if code is not None else "CrashLoopBackOff"
            )
            return Match(
                "Pod",
                reason_text,
                "crash_exit",
                reason_text,
                subject=name,
                obj=pod,
            )
    if pod.get("phase") == "Pending":
        # A pod waiting on an unbound claim is a storage fault, not a scheduling one; the
        # generic answer would send the reader to the scheduler for a missing volume.
        pending = [c for c in pod.get("claims") or [] if claim_pending(snap, c)]
        if pending:
            return Match(
                "Pod",
                "Pending",
                "scheduling_pvc",
                f"claim {pending[0]} is not bound",
                subject=name,
                obj=pod,
            )
        return Match("Pod", "Pending", "scheduling_resources", "Pending", subject=name, obj=pod)
    if pod.get("phase") == "Running" and not pod.get("ready"):
        return Match("Pod", "NotReady", "probe", "Running but not ready", subject=name, obj=pod)
    return None


def claim_pending(snap: Snapshot, name: str) -> bool:
    return any(p.get("name") == name and p.get("phase") == "Pending" for p in snap.pvcs)


def classify_event(event: dict) -> Match | None:
    reason = event.get("reason") or ""
    issue = SCHEDULING_EVENTS.get(reason)
    if issue is None:
        return None
    return Match(
        "Event",
        reason,
        issue,
        (event.get("message") or "")[:80],
        subject=event.get("involved") or "",
        obj=event,
    )


def classify_endpoints(endpoint: dict) -> Match | None:
    if not endpoint.get("empty"):
        return None
    return Match(
        "Endpoints",
        "Empty",
        "network_selector",
        "the Service has no ready endpoints",
        subject=endpoint.get("name") or "",
        obj=endpoint,
    )


def classify_quota(quota: dict) -> Match | None:
    if not quota.get("exhausted"):
        return None
    return Match(
        "ResourceQuota",
        "Exhausted",
        "quota",
        "a quota is fully used",
        subject=quota.get("name") or "",
        obj=quota,
    )


def classify_policy(policy: dict) -> Match | None:
    """A deny-all Ingress policy over a namespace whose pods are healthy.

    This is the only way 06 is visible: every pod Ready, every endpoint populated, no
    event, and nothing wrong except that the traffic cannot arrive.
    """
    if "Ingress" not in (policy.get("types") or []):
        return None
    if policy.get("ingress_rules"):
        return None
    return Match(
        "NetworkPolicy",
        "DenyAllIngress",
        "network_policy",
        f"{policy.get('name')} denies all ingress",
        subject=policy.get("name") or "",
        obj=policy,
    )


def classify_workload(workload: dict, kind: str) -> Match | None:
    """A controller with fewer ready replicas than it wants."""
    desired = workload.get("replicas") or 0
    ready = workload.get("ready") or 0
    if desired and ready < desired:
        return Match(
            kind,
            "Unavailable",
            "rollout_stuck",
            f"{ready}/{desired} ready",
            subject=workload.get("name") or "",
            ready_replicas=ready,
            obj=workload,
        )
    for condition in workload.get("conditions") or []:
        if condition.get("reason") == "ProgressDeadlineExceeded":
            return Match(
                kind,
                "ProgressDeadlineExceeded",
                "rollout_stuck",
                "rollout made no progress",
                subject=workload.get("name") or "",
                ready_replicas=ready,
                obj=workload,
            )
    return None


def classify_ingress(ingress: dict, snap: Snapshot) -> Match | None:
    """An Ingress whose backend the Service cannot serve: the source of a 503."""
    services = {s.get("name"): s for s in snap.services}
    for backend in ingress.get("backends") or []:
        name, number = backend.get("name"), backend.get("port")
        port_name = backend.get("port_name")
        subject = ingress.get("name") or ""
        service = services.get(name)
        if service is None:
            return Match(
                "Ingress",
                "NoBackend",
                "ingress_backend",
                f"service {name} does not exist",
                subject=subject,
                obj=ingress,
            )
        ports = service.get("ports") or []
        if number is not None and not any(p.get("port") == number for p in ports):
            have = ", ".join(str(p.get("port")) for p in ports) or "none"
            return Match(
                "Ingress",
                "PortMismatch",
                "ingress_backend",
                f"routes to {name}:{number}, Service exposes {have}",
                subject=subject,
                obj=ingress,
            )
        if port_name is not None and not any(p.get("name") == port_name for p in ports):
            return Match(
                "Ingress",
                "PortMismatch",
                "ingress_backend",
                f"routes to {name}:{port_name}, which the Service does not name",
                subject=subject,
                obj=ingress,
            )
    return None


def classify_hpa(hpa: dict) -> Match | None:
    for condition in hpa.get("conditions") or []:
        if condition.get("type") == "ScalingActive" and condition.get("status") == "False":
            return Match(
                "HorizontalPodAutoscaler",
                "ScalingInactive",
                "autoscaling",
                str(condition.get("reason") or "ScalingActive is false"),
                subject=hpa.get("name") or "",
                obj=hpa,
            )
    return None


def classify_job(job: dict) -> Match | None:
    for condition in job.get("conditions") or []:
        if condition.get("type") == "Failed":
            return Match(
                "Job",
                "Failed",
                "rollout_stuck",
                str(condition.get("reason") or "the Job failed"),
                subject=job.get("name") or "",
                obj=job,
            )
    return None


def classify_pdb(pdb: dict) -> Match | None:
    if pdb.get("allowed") == 0 and (pdb.get("current") or 0) < (pdb.get("desired") or 0):
        return Match(
            "PodDisruptionBudget",
            "Blocked",
            "rollout_stuck",
            "no disruptions allowed while unhealthy",
            subject=pdb.get("name") or "",
            obj=pdb,
        )
    return None


def matches(snap: Snapshot) -> list[Match]:
    """Every match, in the order the diagnosis has always considered them."""
    found: list[Match] = []
    for pod in snap.pods:
        match = classify_pod(pod, snap)
        if match is not None:
            found.append(match)
    for event in snap.events:
        match = classify_event(event)
        if match is not None:
            found.append(match)
    for endpoint in snap.endpoints:
        match = classify_endpoints(endpoint)
        if match is not None:
            found.append(match)
    for quota in snap.quotas:
        match = classify_quota(quota)
        if match is not None:
            found.append(match)
    # Everything below is new detection. It comes after the rules above so that
    # `first()` keeps returning what the diagnosis returned before this change.
    for policy in snap.networkpolicies:
        match = classify_policy(policy)
        if match is not None:
            found.append(match)
    for kind, workloads in (
        ("Deployment", snap.deployments),
        ("StatefulSet", snap.statefulsets),
        ("DaemonSet", snap.daemonsets),
    ):
        for workload in workloads:
            match = classify_workload(workload, kind)
            if match is not None:
                found.append(match)
    for ingress in snap.ingresses:
        match = classify_ingress(ingress, snap)
        if match is not None:
            found.append(match)
    for hpa in snap.hpas:
        match = classify_hpa(hpa)
        if match is not None:
            found.append(match)
    for job in snap.jobs:
        match = classify_job(job)
        if match is not None:
            found.append(match)
    for pdb in snap.pdbs:
        match = classify_pdb(pdb)
        if match is not None:
            found.append(match)
    return found


def first(snap: Snapshot) -> tuple[str, str, str]:
    """(kind, reason, issue) for the signature: the first match, or healthy."""
    found = matches(snap)
    if not found:
        return "Workload", "Healthy", "healthy"
    match = found[0]
    return match.kind, match.reason, match.issue
