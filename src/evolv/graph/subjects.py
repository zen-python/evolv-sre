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
    """Objects an API result concerns: each item, and each item's owners.

    A pod list names the controllers that own its pods; recording those owners is what
    lets a fix target the controller instead of the pod, from evidence alone.
    """
    if not isinstance(result, dict):
        return []
    items = result.get("items") if "items" in result else [result]
    out: list[dict] = []
    for item in items or []:
        meta = (item or {}).get("metadata") or {}
        if meta.get("name"):
            ref = subject(
                item.get("kind", ""), meta["name"], meta.get("namespace", ""), meta.get("uid", "")
            )
            if ref not in out:
                out.append(ref)
        for owner in meta.get("ownerReferences") or []:
            kind = str(owner.get("kind", ""))
            name = str(owner.get("name", ""))
            if not (kind and name):
                continue
            ref = subject(
                kind if kind in KIND_FOR_RESOURCE.values() else normalize_kind(kind),
                name,
                meta.get("namespace", ""),
                owner.get("uid", ""),
            )
            if ref not in out:
                out.append(ref)
    return out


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


# kubectl short names, written out rather than guessed by prefix. `po` is Pod and
# nothing else; `deploy` is Deployment; an unknown or ambiguous name raises instead of
# silently matching whatever happens to share a prefix. v3.2 can fill this from
# discovery short names.
SHORT_NAMES: dict[str, str] = {
    "po": "Pod",
    "pods": "Pod",
    "pod": "Pod",
    "deploy": "Deployment",
    "deployment": "Deployment",
    "deployments": "Deployment",
    "rs": "ReplicaSet",
    "replicaset": "ReplicaSet",
    "replicasets": "ReplicaSet",
    "sts": "StatefulSet",
    "statefulset": "StatefulSet",
    "statefulsets": "StatefulSet",
    "ds": "DaemonSet",
    "daemonset": "DaemonSet",
    "daemonsets": "DaemonSet",
    "job": "Job",
    "jobs": "Job",
    "cj": "CronJob",
    "cronjob": "CronJob",
    "cronjobs": "CronJob",
    "svc": "Service",
    "service": "Service",
    "services": "Service",
    "ep": "Endpoints",
    "endpoints": "Endpoints",
    "endpointslice": "EndpointSlice",
    "endpointslices": "EndpointSlice",
    "ing": "Ingress",
    "ingress": "Ingress",
    "ingresses": "Ingress",
    "netpol": "NetworkPolicy",
    "networkpolicy": "NetworkPolicy",
    "networkpolicies": "NetworkPolicy",
    "pvc": "PersistentVolumeClaim",
    "persistentvolumeclaim": "PersistentVolumeClaim",
    "persistentvolumeclaims": "PersistentVolumeClaim",
    "pdb": "PodDisruptionBudget",
    "poddisruptionbudget": "PodDisruptionBudget",
    "hpa": "HorizontalPodAutoscaler",
    "horizontalpodautoscaler": "HorizontalPodAutoscaler",
    "quota": "ResourceQuota",
    "resourcequota": "ResourceQuota",
    "limitrange": "LimitRange",
    "no": "Node",
    "node": "Node",
    "nodes": "Node",
    "ev": "Event",
    "event": "Event",
    "events": "Event",
    "cm": "ConfigMap",
    "configmap": "ConfigMap",
    "configmaps": "ConfigMap",
    "crd": "CustomResourceDefinition",
    "customresourcedefinition": "CustomResourceDefinition",
}

# Inputs that match more than one kind are refused, never guessed.
AMBIGUOUS = {"p": ("Pod", "PersistentVolumeClaim")}


class UnknownKind(ValueError):
    """A kind name that is not in the alias table: refused rather than guessed."""


def normalize_kind(kind: str) -> str:
    """Map a kubectl short name or a proper kind to the proper kind."""
    key = kind.strip().lower()
    if key in AMBIGUOUS:
        raise UnknownKind(
            f"{kind!r} is ambiguous: {', '.join(AMBIGUOUS[key])}; write the kind in full"
        )
    if key in SHORT_NAMES:
        return SHORT_NAMES[key]
    raise UnknownKind(f"unknown object kind {kind!r}; known short names: {sorted(SHORT_NAMES)}")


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
        # A Pod whose name starts with its controller's name is that controller's pod,
        # and the controller is where a fix belongs: a Pod's spec is mostly immutable.
        if ref.get("kind") in OWNER_CHAIN and str(ref.get("name", "")).startswith(want_name + "-"):
            return True
    return False


# A fix never targets a Pod: its spec is mostly immutable, and a controller owns it.
PATCHABLE_KINDS = (
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "ReplicaSet",
    "Job",
    "CronJob",
    "Service",
    "Ingress",
    "NetworkPolicy",
    "ResourceQuota",
    "LimitRange",
    "HorizontalPodAutoscaler",
    "PodDisruptionBudget",
    "PersistentVolumeClaim",
)


def controller_for(target: dict | None, cited: list[dict]) -> dict | None:
    """The object a fix may target, derived from evidence and the owner chain only.

    A Pod-rooted finding resolves to the controller whose name the Pod carries, and
    only when the cited evidence names such a controller. Nothing here consults the
    model: a target it invented is not in this chain and is rejected upstream.
    """
    if target is None:
        return None
    kind, name = target.get("kind"), str(target.get("name", ""))
    if kind in PATCHABLE_KINDS:
        return target
    if kind == "Pod":
        for owner in OWNER_CHAIN.get("Pod", ()):
            if any(
                r.get("kind") == owner and name.startswith(str(r.get("name", "")) + "-")
                for r in cited
            ):
                owner_ref = next(
                    r
                    for r in cited
                    if r.get("kind") == owner and name.startswith(str(r.get("name", "")) + "-")
                )
                return {**owner_ref, "namespace": target.get("namespace", "")}
    return None
