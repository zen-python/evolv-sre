"""Which objects an evidence item is about.

Spec v3.1.1 §3. Existence is not support: a valid id cited for another workload is a
wrong citation. Every evidence item therefore carries the objects it concerns, and a
citation passes only when one of them is the RCA target or sits on its owner chain.

Subjects come from the tool wrapper, never from the model: from the API result for
T0/T1, and from the broker request paths a script used for T2.
"""

from __future__ import annotations

import re
from typing import Any

# /api/v1/namespaces/<ns>/pods/<name>, /apis/apps/v1/namespaces/<ns>/deployments/<name>
_NS_PATH = re.compile(
    r"^/api(s/[^/]+/[^/]+)?/namespaces/(?P<ns>[^/]+)/(?P<res>[^/]+)(/(?P<name>[^/?]+))?"
)
_CLUSTER_PATH = re.compile(r"^/api(s/[^/]+/[^/]+)?/(?P<res>[^/]+)(/(?P<name>[^/?]+))?")

KIND_FOR_RESOURCE = {
    "pods": "Pod",
    "deployments": "Deployment",
    "replicasets": "ReplicaSet",
    "statefulsets": "StatefulSet",
    "daemonsets": "DaemonSet",
    "jobs": "Job",
    "cronjobs": "CronJob",
    "services": "Service",
    "endpoints": "Endpoints",
    "endpointslices": "EndpointSlice",
    "ingresses": "Ingress",
    "networkpolicies": "NetworkPolicy",
    "persistentvolumeclaims": "PersistentVolumeClaim",
    "horizontalpodautoscalers": "HorizontalPodAutoscaler",
    "resourcequotas": "ResourceQuota",
    "limitranges": "LimitRange",
    "nodes": "Node",
    "events": "Event",
    "configmaps": "ConfigMap",
}

# The chain a citation may name instead of the target itself: a Deployment is the
# reason its pods crash, and a Service's endpoints empty because of it.
OWNER_CHAIN = {
    "Pod": ("ReplicaSet", "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"),
    "ReplicaSet": ("Deployment",),
    "EndpointSlice": ("Service", "Deployment", "StatefulSet", "DaemonSet"),
    "Endpoints": ("Service",),
}


def subject(kind: str, name: str, namespace: str = "", uid: str = "") -> dict:
    return {"kind": kind, "name": name, "namespace": namespace, "uid": uid}


def from_result(result: Any) -> list[dict]:
    """Objects an API result concerns: one, or every item of a list."""
    if not isinstance(result, dict):
        return []
    if "items" in result:
        out = []
        for item in result.get("items") or []:
            meta = (item or {}).get("metadata") or {}
            if meta.get("name"):
                out.append(
                    subject(item.get("kind", ""), meta["name"], meta.get("namespace", ""),
                            meta.get("uid", ""))
                )
        return out
    meta = result.get("metadata") or {}
    if meta.get("name"):
        return [subject(result.get("kind", ""), meta["name"], meta.get("namespace", ""),
                        meta.get("uid", ""))]
    return []


def from_path(path: str) -> dict | None:
    """The object a broker request path names, if it names one."""
    match = _NS_PATH.match(path) or _CLUSTER_PATH.match(path)
    if not match:
        return None
    res = match.group("res")
    name = match.group("name")
    if not name or res not in KIND_FOR_RESOURCE:
        return None
    return subject(KIND_FOR_RESOURCE[res], name, match.groupdict().get("ns") or "")


def from_paths(paths: list[str]) -> list[dict]:
    seen: list[dict] = []
    for path in paths:
        ref = from_path(path)
        if ref and ref not in seen:
            seen.append(ref)
    return seen


def parse_target(target: str, namespace: str = "") -> dict | None:
    """`ns/kind/name` or `kind/name` as the CLI accepts it."""
    parts = [p for p in (target or "").split("/") if p]
    if len(parts) == 3:
        return subject(normalize_kind(parts[1]), parts[2], parts[0])
    if len(parts) == 2:
        return subject(normalize_kind(parts[0]), parts[1], namespace)
    return None


def normalize_kind(kind: str) -> str:
    """`deploy`, `deployment` and `Deployment` are the same kind; so are `svc`, `service`."""
    key = kind.strip().lower()
    for resource, proper in KIND_FOR_RESOURCE.items():
        names = {proper.lower(), resource, resource[:-1]}
        if key in names or (len(key) >= 3 and any(n.startswith(key) for n in names)):
            return proper
    return kind


def supports(cited: list[dict], target: dict | None, rca_resource: str = "") -> bool:
    """Does any cited subject concern the RCA target or its owner chain?"""
    if not cited:
        return False
    if target is None:
        return True  # nothing to compare against; the excerpt check still applies
    want_kind, want_name = target["kind"], target["name"]
    allowed = {(want_kind, want_name)} | {(k, want_name) for k in OWNER_CHAIN.get(want_kind, ())}
    if "/" in rca_resource:
        kind, name = rca_resource.split("/", 1)
        allowed.add((KIND_FOR_RESOURCE.get(kind.lower() + "s", kind), name))
    for ref in cited:
        if (ref.get("kind"), ref.get("name")) in allowed:
            return True
        # A pod whose name starts with its owner's name is that owner's pod.
        if ref.get("kind") == want_kind and str(ref.get("name", "")).startswith(want_name + "-"):
            return True
    return False
