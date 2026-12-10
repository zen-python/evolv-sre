"""The finding model (SPEC-v3.1 §2.2) and the rules that decide its severity.

A finding is one failing object, not one symptom: ten crashing replicas are one row
about the Deployment that owns them. Its id is stable across refreshes — a cluster
fingerprint, the object's kind and uid, and the issue — so a screen can keep its cursor
on the same row while the cluster changes underneath it.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from evolv.refs import ObjRef

Severity = Literal["CRIT", "WARN", "INFO"]
State = Literal["new", "diagnosed", "known"]

# Deterministic severity, from the class alone (SPEC-v3.1 §2.1): no model decides it.
CRIT = frozenset(
    {
        "image_pull",
        "crash_oom",
        "config_missing_reference",
        "scheduling_resources",
        "scheduling_taint",
        "scheduling_pvc",
        "network_selector",
        "network_policy",
        "ingress_backend",
        "admission_webhook",
        "quota",
        "node_pressure",
    }
)
INFO = frozenset({"autoscaling", "healthy"})


def severity_for(
    issue: str, *, ready_replicas: int | None = None, unverified: bool = False
) -> Severity:
    """CRIT when no ready capacity or a data path is down, WARN when degraded.

    A workload that still has ready replicas is degraded, not down, whatever its class:
    the distinction is capacity, and `ready_replicas` is what the cluster says about it.
    """
    if issue in INFO:
        return "INFO"
    if unverified:
        # A hint the cluster cannot prove is never ranked as a fault: the worst it can be
        # is a warning that something is worth investigating.
        return "WARN"
    if ready_replicas is not None:
        # SPEC-v3.1 §2.1: CRIT when no ready capacity is left, WARN when degraded. The
        # count decides, not the class: a crash loop with nothing ready is a fault
        # whatever its class, and a crash loop beside two healthy replicas is not.
        return "CRIT" if ready_replicas == 0 else "WARN"
    return "CRIT" if issue in CRIT else "WARN"


def finding_id(cluster_fp: str, workload: ObjRef, issue: str) -> str:
    """Stable across refreshes: the same object with the same issue keeps its id."""
    basis = f"{cluster_fp}:{workload.kind}:{workload.key()}:{issue}"
    return "F" + hashlib.sha256(basis.encode()).hexdigest()[:10]


class Finding(BaseModel):
    id: str
    severity: Severity
    issue: str = Field(description="taxonomy class, e.g. crash_oom")
    workload: ObjRef = Field(description="the grouping owner: a Deployment, not a Pod")
    namespace: str
    detail: str = Field(max_length=80, description="one sanitized line")
    since: datetime
    count: int = Field(default=1, description="grouped pods or replicas affected")
    signature: str = ""
    state: State = "new"
    last_diagnosis: datetime | None = None
    unverified: bool = Field(
        default=False, description="a hint the cluster cannot prove; never CRIT"
    )

    @classmethod
    def build(
        cls,
        *,
        cluster_fp: str,
        issue: str,
        workload: ObjRef,
        detail: str,
        since: datetime | None = None,
        count: int = 1,
        signature: str = "",
        ready_replicas: int | None = None,
        state: State = "new",
        last_diagnosis: datetime | None = None,
        unverified: bool = False,
    ) -> Finding:
        return cls(
            id=finding_id(cluster_fp, workload, issue),
            severity=severity_for(issue, ready_replicas=ready_replicas, unverified=unverified),
            issue=issue,
            workload=workload,
            namespace=workload.namespace,
            detail=detail,
            since=since or datetime.now(UTC),
            count=count,
            signature=signature,
            state=state,
            last_diagnosis=last_diagnosis,
            unverified=unverified,
        )
