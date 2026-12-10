"""Turn a snapshot into findings: one row per failing workload, not per pod.

Ten crashing replicas are one finding about the Deployment that owns them, so matches are
grouped by (workload, issue) and the group's size becomes `count`. The workload is the
controller the owner chain names; a pod with no controller is its own row, because there
is nothing better to point at and pretending otherwise would hide it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from evolv.refs import ObjRef
from evolv.scanner.classify import Match, matches
from evolv.scanner.model import Finding
from evolv.scanner.snapshot import Snapshot

# Control characters are stripped rather than escaped: a detail is rendered as text, and
# cluster strings are untrusted (SPEC-v3.1 §2.1).
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def sanitize(text: str, limit: int = 80) -> str:
    """One line of printable text, cut to `limit` characters."""
    flat = _CONTROL.sub(" ", text or "")
    flat = " ".join(flat.split())
    return flat[:limit]


def workload_for(match: Match, snap: Snapshot) -> ObjRef:
    """The object a finding is about: the controller for a pod, the object otherwise."""
    if match.kind == "Pod":
        owner = snap.owner_of(match.obj)
        if owner is not None:
            return ObjRef(
                kind=str(owner.get("kind") or "Pod"),
                name=str(owner.get("name") or match.subject),
                namespace=snap.namespace,
                uid=str(owner.get("uid") or ""),
            )
    return ObjRef(
        kind=match.kind,
        name=match.subject,
        namespace=snap.namespace,
        uid=str((match.obj or {}).get("uid") or ""),
    )


def _since(match: Match) -> datetime:
    raw = (match.obj or {}).get("started")
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(UTC)


def scan(snap: Snapshot, cluster_fp: str) -> list[Finding]:
    """Every finding in the snapshot, worst first.

    Severity is decided per finding; the order puts CRIT before WARN before INFO and, at
    equal severity, the oldest first, so a screen does not reshuffle between refreshes.
    """
    groups: dict[tuple[str, str], list[Match]] = {}
    for match in matches(snap):
        workload = workload_for(match, snap)
        groups.setdefault((workload.key(), match.issue), []).append(match)
    findings: list[Finding] = []
    for (_, issue), items in groups.items():
        head = items[0]
        workload = workload_for(head, snap)
        count = len(items)
        detail = sanitize(f"{head.detail} x{count}" if count > 1 else head.detail)
        findings.append(
            Finding.build(
                cluster_fp=cluster_fp,
                issue=issue,
                workload=workload,
                detail=detail,
                since=min(_since(item) for item in items),
                count=count,
                signature=f"{head.kind}:{head.reason}:{issue}",
                ready_replicas=head.ready_replicas,
            )
        )
    rank = {"CRIT": 0, "WARN": 1, "INFO": 2}
    return sorted(findings, key=lambda f: (rank[f.severity], f.since, f.workload.name))
