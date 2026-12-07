"""Pure observations: JSON in, a verdict out. No kubectl, no cluster, no clock.

Each one answers the question a scenario's precondition asks, and is written as a
pure function so the fixtures' expectations can be tested without a cluster.
"""

from __future__ import annotations


def backends_of(ingress: dict) -> list[tuple[str, int | None, str | None]]:
    """Re-exported: the parser lives in the graph, where the snapshot also uses it."""
    from evolv.graph.triage import ingress_backends

    return ingress_backends(ingress)


def ingress_backend_problem(
    ingresses: list[dict], services: list[dict], endpoints: list[dict]
) -> str:
    """Why an Ingress would answer 503, in one sentence, or "" when its backend is sound."""
    svc = {(s.get("metadata") or {}).get("name"): s for s in services}
    eps = {(e.get("metadata") or {}).get("name"): e for e in endpoints}
    for ingress in ingresses:
        for name, number, port_name in backends_of(ingress):
            service = svc.get(name)
            if service is None:
                return f"the Ingress names service {name!r}, which does not exist"
            ports = (service.get("spec") or {}).get("ports") or []
            if number is not None and not any(p.get("port") == number for p in ports):
                have = ", ".join(str(p.get("port")) for p in ports) or "none"
                return f"the Ingress routes to {name}:{number}, but the Service exposes {have}"
            if port_name is not None and not any(p.get("name") == port_name for p in ports):
                return f"the Ingress routes to {name}:{port_name}, a port the Service does not name"
            subsets = (eps.get(name) or {}).get("subsets") or []
            if not any(s.get("addresses") for s in subsets):
                return f"the Ingress backend {name} has no ready endpoints"
    return ""


def hpa_condition(hpas: list[dict]) -> str:
    """The reason an autoscaler cannot compute, preferring ScalingActive, or "" if it can."""
    inactive = [
        c
        for h in hpas
        for c in ((h.get("status") or {}).get("conditions") or [])
        if str(c.get("status")) == "False"
    ]
    for wanted in ("ScalingActive", "AbleToScale"):
        for condition in inactive:
            if condition.get("type") == wanted:
                return str(condition.get("reason") or "")
    return str(inactive[0].get("reason") or "") if inactive else ""


def ready_replicas(deployment: dict) -> int:
    return int((deployment.get("status") or {}).get("readyReplicas") or 0)


def target_deployment(deployments: list[dict], target: str) -> dict:
    """The Deployment a scenario's target names, or the only one in the namespace."""
    name = target.split("/")[-1] if target else ""
    for deployment in deployments:
        if (deployment.get("metadata") or {}).get("name") == name:
            return deployment
    return deployments[0] if len(deployments) == 1 else {}


def replicas_short(deployment: dict) -> bool:
    """The cluster wanted more replicas than it could run: quota, capacity or a taint."""
    if not deployment:
        return False
    spec = deployment.get("spec") or {}
    status = deployment.get("status") or {}
    desired = int(spec.get("replicas") or 0)
    return desired > 0 and int(status.get("readyReplicas") or 0) < desired


def all_pods_ready(pods: list[dict]) -> bool:
    """Every pod Running and every container ready: the decoy's whole premise."""
    if not pods:
        return False
    for pod in pods:
        if (pod.get("status") or {}).get("phase") != "Running":
            return False
        statuses = (pod.get("status") or {}).get("containerStatuses") or []
        if not statuses or not all(s.get("ready") for s in statuses):
            return False
    return True
