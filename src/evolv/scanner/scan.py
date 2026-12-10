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
from evolv.scanner.classify import DEFAULT_WINDOWS, Match, Windows, hints, matches
from evolv.scanner.model import Finding
from evolv.scanner.snapshot import Snapshot

# Cluster strings are untrusted and a detail is rendered as text (SPEC-v3.1 §2.1). Three
# families have to go, and each for its own reason:
#
# - terminal escapes: a CSI sequence moves the cursor or repaints the screen;
# - bidi and format controls: they reorder what a reader sees, which is how a log line can
#   be made to read as its opposite;
# - control characters: they break a single-line layout.
# Square brackets are then rewritten, so no renderer can ever read a tag in the text.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[@-Z\\-_]")
_BIDI = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f\x80-\x9f]")
_BRACKETS = str.maketrans({"[": "(", "]": ")"})


def sanitize(text: str, limit: int = 80) -> str:
    """One line of inert, printable text, cut to `limit` characters.

    Order matters: escapes are removed before control characters, because a CSI sequence
    contains one, and stripping it first would leave the payload behind as `[31m`.
    """
    flat = _ANSI.sub("", text or "")
    flat = _BIDI.sub("", flat)
    flat = _CONTROL.sub(" ", flat)
    flat = " ".join(flat.split())
    return flat.translate(_BRACKETS)[:limit]


def ready_capacity(workload: ObjRef, snap: Snapshot, match: Match) -> int | None:
    """How many replicas of this workload are ready, as the cluster reports it.

    A pod-level finding inherits its controller's capacity: a crash loop in one replica
    of a healthy Deployment is degradation, not an outage.
    """
    if match.ready_replicas is not None:
        return match.ready_replicas
    if workload.kind == "Job":
        # A Job's capacity is its successful completions: a Job that gave up has none.
        for job in snap.jobs:
            if job.get("name") == workload.name:
                return int(job.get("succeeded") or 0)
        return None
    for workloads in (snap.deployments, snap.statefulsets, snap.daemonsets):
        for entry in workloads:
            if entry.get("name") == workload.name:
                return int(entry.get("ready") or 0)
    if workload.kind == "Pod":
        return 1 if (match.obj or {}).get("ready") else 0
    return None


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


def scan(snap: Snapshot, cluster_fp: str, windows: Windows = DEFAULT_WINDOWS) -> list[Finding]:
    """Every finding in the snapshot, worst first.

    Severity is decided per finding; the order puts CRIT before WARN before INFO and, at
    equal severity, the oldest first, so a screen does not reshuffle between refreshes.
    """
    groups: dict[tuple[str, str], list[Match]] = {}
    for match in matches(snap, windows):
        workload = workload_for(match, snap)
        groups.setdefault((workload.key(), match.issue), []).append(match)
    # Hints are grouped the same way and marked, so a screen can show them as something to
    # investigate rather than as a fault.
    for match in hints(snap, windows):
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
                ready_replicas=ready_capacity(workload, snap, head),
                unverified=head.unverified,
            )
        )
    rank = {"CRIT": 0, "WARN": 1, "INFO": 2}
    return sorted(findings, key=lambda f: (rank[f.severity], f.since, f.workload.name))
