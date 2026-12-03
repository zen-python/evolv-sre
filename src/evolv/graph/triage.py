"""Deterministic triage snapshot: cheap, consistent, feeds the failure signature.

Runs before any model call, over the broker. Never raises: a failed probe is
recorded as absent so the signature stays stable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from evolv.memory.runbooks import signature as make_signature

# Failure taxonomy (spec 10).
TAXONOMY = [
    "image_pull",
    "crash_oom",
    "crash_exit",
    "probe",
    "scheduling_resources",
    "scheduling_taint",
    "scheduling_pvc",
    "config_missing_reference",
    "network_selector",
    "network_policy",
    "network_dns",
    "ingress_backend",
    "rollout_stuck",
    "quota",
    "node_pressure",
    "admission_webhook",
    "autoscaling",
    "healthy",
]


@dataclass
class Snapshot:
    namespace: str
    pods: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    endpoints: list[dict] = field(default_factory=list)
    pvcs: list[dict] = field(default_factory=list)
    quotas: list[dict] = field(default_factory=list)
    nodes: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "namespace": self.namespace,
            "pods": self.pods,
            "events": self.events,
            "endpoints": self.endpoints,
            "pvcs": self.pvcs,
            "quotas": self.quotas,
            "nodes": self.nodes,
            "errors": self.errors,
        }


def _pod_summary(p: dict) -> dict:
    status = p.get("status") or {}
    containers = status.get("containerStatuses") or []
    last_term = None
    for c in containers:
        lt = (c.get("lastState") or {}).get("terminated")
        if lt:
            last_term = {"reason": lt.get("reason"), "exitCode": lt.get("exitCode")}
    waiting = [
        c.get("state", {}).get("waiting", {}).get("reason")
        for c in containers
        if c.get("state", {}).get("waiting")
    ]
    return {
        "name": (p.get("metadata") or {}).get("name"),
        "phase": status.get("phase"),
        "reasons": [r for r in waiting if r],
        "restarts": sum(c.get("restartCount", 0) for c in containers),
        "last_termination": last_term,
        "ready": all(c.get("ready") for c in containers) if containers else False,
        "node": (p.get("spec") or {}).get("nodeName"),
        "labels": (p.get("metadata") or {}).get("labels") or {},
    }


def _classify(s: Snapshot) -> tuple[str, str, str]:
    """(kind, reason, error_class) for the signature, from evidence only."""
    for pod in s.pods:
        for reason in pod["reasons"]:
            if reason in ("ImagePullBackOff", "ErrImagePull", "InvalidImageName"):
                return "Pod", reason, "image_pull"
            if reason in ("CreateContainerConfigError", "CreateContainerError"):
                return "Pod", reason, "config_missing_reference"
            if reason == "CrashLoopBackOff":
                lt = pod.get("last_termination") or {}
                if lt.get("reason") == "OOMKilled":
                    return "Pod", "OOMKilled", "crash_oom"
                return "Pod", "CrashLoopBackOff", f"crash_exit_{lt.get('exitCode')}"
        if pod["phase"] == "Pending":
            return "Pod", "Pending", "scheduling"
        if pod["phase"] == "Running" and not pod["ready"]:
            return "Pod", "NotReady", "probe"
    for ev in s.events:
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
    for ep in s.endpoints:
        if ep.get("empty"):
            return "Endpoints", "Empty", "network_selector"
    for q in s.quotas:
        if q.get("exhausted"):
            return "ResourceQuota", "Exhausted", "quota"
    return "Workload", "Healthy", "healthy"


async def triage_snapshot(fetch, namespace: str, target: str | None = None) -> Snapshot:
    """fetch(path) -> dict, already redacted by the broker."""
    snap = Snapshot(namespace=namespace)

    async def probe(name: str, path: str, sink: list) -> None:
        try:
            data = await fetch(path)
        except Exception as exc:
            snap.errors.append(f"{name}: {exc}")
            return
        sink.extend(data.get("items") or [])

    await probe("pods", f"/api/v1/namespaces/{namespace}/pods", snap.pods)
    snap.pods = [_pod_summary(p) for p in snap.pods]
    await probe("events", f"/api/v1/namespaces/{namespace}/events", snap.events)
    snap.events = [
        {
            "reason": e.get("reason"),
            "message": (e.get("message") or "")[:300],
            "involved": (e.get("involvedObject") or {}).get("name"),
            "count": e.get("count"),
            "last": e.get("lastTimestamp"),
        }
        for e in snap.events
    ][-30:]
    await probe("endpoints", f"/api/v1/namespaces/{namespace}/endpoints", snap.endpoints)
    snap.endpoints = [
        {
            "name": (e.get("metadata") or {}).get("name"),
            "empty": not any((s.get("addresses") or []) for s in (e.get("subsets") or [])),
        }
        for e in snap.endpoints
    ]
    await probe("pvcs", f"/api/v1/namespaces/{namespace}/persistentvolumeclaims", snap.pvcs)
    snap.pvcs = [
        {"name": (p.get("metadata") or {}).get("name"), "phase": p.get("status", {}).get("phase")}
        for p in snap.pvcs
    ]
    await probe("quotas", f"/api/v1/namespaces/{namespace}/resourcequotas", snap.quotas)
    snap.quotas = [
        {
            "name": (q.get("metadata") or {}).get("name"),
            "exhausted": any(
                status.get("hard", {}).get(k) == status.get("used", {}).get(k)
                for k in status.get("hard", {})
            ),
        }
        for q in snap.quotas
        for status in [q.get("status") or {}]
    ]
    await probe("nodes", "/api/v1/nodes", snap.nodes)
    snap.nodes = [
        {
            "name": (n.get("metadata") or {}).get("name"),
            "conditions": {
                c.get("type"): c.get("status")
                for c in (n.get("status") or {}).get("conditions") or []
            },
        }
        for n in snap.nodes
    ]
    return snap


def signature_for(snap: Snapshot) -> str:
    kind, reason, error_class = _classify(snap)
    return make_signature(kind, reason, error_class)


def snapshot_json(snap: Snapshot) -> str:
    return json.dumps(snap.as_dict(), default=str)[:8000]


def summarize_for_prompt(snap: Snapshot) -> str:
    return json.dumps(snap.as_dict(), default=str)[:6000]
