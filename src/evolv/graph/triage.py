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
    # The sources a scanner needs and a pod-centric snapshot never had (SPEC-v3.1 §2.1).
    services: list[dict] = field(default_factory=list)
    ingresses: list[dict] = field(default_factory=list)
    hpas: list[dict] = field(default_factory=list)
    pdbs: list[dict] = field(default_factory=list)
    jobs: list[dict] = field(default_factory=list)
    cronjobs: list[dict] = field(default_factory=list)
    statefulsets: list[dict] = field(default_factory=list)
    daemonsets: list[dict] = field(default_factory=list)
    replicasets: list[dict] = field(default_factory=list)
    deployments: list[dict] = field(default_factory=list)
    networkpolicies: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "namespace": self.namespace,
            "pods": self.pods,
            "events": self.events,
            "endpoints": self.endpoints,
            "pvcs": self.pvcs,
            "quotas": self.quotas,
            "nodes": self.nodes,
            "services": self.services,
            "ingresses": self.ingresses,
            "hpas": self.hpas,
            "pdbs": self.pdbs,
            "jobs": self.jobs,
            "cronjobs": self.cronjobs,
            "statefulsets": self.statefulsets,
            "daemonsets": self.daemonsets,
            "replicasets": self.replicasets,
            "deployments": self.deployments,
            "networkpolicies": self.networkpolicies,
            "errors": self.errors,
        }

    def owner_of(self, pod: dict) -> dict | None:
        """The controller a pod belongs to: ReplicaSet -> Deployment, or the kind itself.

        Ten crashing replicas are one finding about the Deployment that owns them, so the
        hop through the ReplicaSet is resolved here rather than guessed from a pod name:
        `web-6f9c` could belong to `web` or to `web-6f9c`, and only the API knows which.
        """
        ref = pod.get("owner") or {}
        if not ref:
            return None
        if ref.get("kind") != "ReplicaSet":
            return ref
        rs = next((r for r in self.replicasets if r.get("name") == ref.get("name")), None)
        if rs is None:
            return ref
        return (rs.get("owner") or {}) or ref


def ingress_backends(ingress: dict) -> list[tuple[str, int | None, str | None]]:
    """(service, port number, port name) for every backend an Ingress declares.

    The harness's observation and the snapshot both need this, so it has one owner; a
    second parser would disagree with this one the first time an Ingress used a named
    port.
    """
    spec = ingress.get("spec") or {}
    default = spec.get("defaultBackend") or spec.get("backend") or {}
    candidates = [default] + [
        path.get("backend") or {}
        for rule in spec.get("rules") or []
        for path in ((rule.get("http") or {}).get("paths") or [])
    ]
    found: list[tuple[str, int | None, str | None]] = []
    for backend in candidates:
        service = backend.get("service") or {}
        name = service.get("name")
        port = service.get("port") or {}
        if name:
            found.append((name, port.get("number"), port.get("name")))
    return found


def _owner_ref(obj: dict) -> dict | None:
    """The controlling ownerReference, if the object has one."""
    for ref in (obj.get("metadata") or {}).get("ownerReferences") or []:
        if ref.get("controller"):
            return {
                "kind": ref.get("kind"),
                "name": ref.get("name"),
                "uid": ref.get("uid"),
                "apiVersion": ref.get("apiVersion"),
            }
    return None


def _name_uid_owner(obj: dict) -> dict:
    meta = obj.get("metadata") or {}
    return {"name": meta.get("name"), "uid": meta.get("uid"), "owner": _owner_ref(obj)}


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
        "uid": (p.get("metadata") or {}).get("uid"),
        "owner": _owner_ref(p),
        "started": (status.get("startTime") or None),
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
    # The scanner's sources (SPEC-v3.1 §2.1). Each is tolerant: a forbidden or absent
    # kind lands in `errors` and the rest of the snapshot still stands, because a
    # cluster that hides one resource should not blind the scan to the others.
    await probe("services", f"/api/v1/namespaces/{namespace}/services", snap.services)
    snap.services = [
        {
            **_name_uid_owner(s),
            "selector": (s.get("spec") or {}).get("selector") or {},
            "ports": [
                {"port": p.get("port"), "target": p.get("targetPort"), "name": p.get("name")}
                for p in (s.get("spec") or {}).get("ports") or []
            ],
            "cluster_ip": (s.get("spec") or {}).get("clusterIP"),
        }
        for s in snap.services
    ]
    await probe(
        "ingresses", f"/apis/networking.k8s.io/v1/namespaces/{namespace}/ingresses", snap.ingresses
    )
    snap.ingresses = [
        {
            **_name_uid_owner(i),
            "backends": [
                {"name": name, "port": number, "port_name": port_name}
                for name, number, port_name in ingress_backends(i)
            ],
            "addresses": [
                ing.get("ip") or ing.get("hostname")
                for ing in (i.get("status") or {}).get("loadBalancer", {}).get("ingress") or []
            ],
        }
        for i in snap.ingresses
    ]
    await probe(
        "hpas",
        f"/apis/autoscaling/v2/namespaces/{namespace}/horizontalpodautoscalers",
        snap.hpas,
    )
    snap.hpas = [
        {
            **_name_uid_owner(h),
            "target": (h.get("spec") or {}).get("scaleTargetRef") or {},
            "conditions": [
                {"type": c.get("type"), "status": c.get("status"), "reason": c.get("reason")}
                for c in (h.get("status") or {}).get("conditions") or []
            ],
            "current": (h.get("status") or {}).get("currentReplicas"),
            "desired": (h.get("status") or {}).get("desiredReplicas"),
        }
        for h in snap.hpas
    ]
    # Not in the spec's source table, but without it a namespace behind a default-deny
    # policy looks healthy: every pod Ready, every endpoint populated. 06 would be
    # invisible to a scanner built only from that table.
    await probe(
        "networkpolicies",
        f"/apis/networking.k8s.io/v1/namespaces/{namespace}/networkpolicies",
        snap.networkpolicies,
    )
    snap.networkpolicies = [
        {
            **_name_uid_owner(n),
            "pod_selector": (n.get("spec") or {}).get("podSelector") or {},
            "types": (n.get("spec") or {}).get("policyTypes") or [],
            "ingress_rules": len((n.get("spec") or {}).get("ingress") or []),
            "egress_rules": len((n.get("spec") or {}).get("egress") or []),
        }
        for n in snap.networkpolicies
    ]
    await probe("pdbs", f"/apis/policy/v1/namespaces/{namespace}/poddisruptionbudgets", snap.pdbs)
    snap.pdbs = [
        {
            **_name_uid_owner(b),
            "allowed": (b.get("status") or {}).get("disruptionsAllowed"),
            "current": (b.get("status") or {}).get("currentHealthy"),
            "desired": (b.get("status") or {}).get("desiredHealthy"),
        }
        for b in snap.pdbs
    ]
    await probe("jobs", f"/apis/batch/v1/namespaces/{namespace}/jobs", snap.jobs)
    snap.jobs = [
        {
            **_name_uid_owner(j),
            "failed": (j.get("status") or {}).get("failed"),
            "succeeded": (j.get("status") or {}).get("succeeded"),
            "active": (j.get("status") or {}).get("active"),
            "conditions": [
                {"type": c.get("type"), "reason": c.get("reason")}
                for c in (j.get("status") or {}).get("conditions") or []
            ],
        }
        for j in snap.jobs
    ]
    await probe("cronjobs", f"/apis/batch/v1/namespaces/{namespace}/cronjobs", snap.cronjobs)
    snap.cronjobs = [
        {
            **_name_uid_owner(c),
            "suspended": (c.get("spec") or {}).get("suspend"),
            "last_schedule": (c.get("status") or {}).get("lastScheduleTime"),
            "active": len((c.get("status") or {}).get("active") or []),
        }
        for c in snap.cronjobs
    ]
    for kind, path, sink in (
        ("statefulsets", f"/apis/apps/v1/namespaces/{namespace}/statefulsets", snap.statefulsets),
        ("daemonsets", f"/apis/apps/v1/namespaces/{namespace}/daemonsets", snap.daemonsets),
        ("replicasets", f"/apis/apps/v1/namespaces/{namespace}/replicasets", snap.replicasets),
        ("deployments", f"/apis/apps/v1/namespaces/{namespace}/deployments", snap.deployments),
    ):
        await probe(kind, path, sink)
        sink[:] = [
            {
                **_name_uid_owner(o),
                "replicas": (o.get("spec") or {}).get("replicas"),
                "ready": (o.get("status") or {}).get("readyReplicas") or 0,
                "available": (o.get("status") or {}).get("availableReplicas") or 0,
                "updated": (o.get("status") or {}).get("updatedReplicas") or 0,
                "conditions": [
                    {"type": c.get("type"), "status": c.get("status"), "reason": c.get("reason")}
                    for c in (o.get("status") or {}).get("conditions") or []
                ],
            }
            for o in sink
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
