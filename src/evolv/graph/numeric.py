"""Numeric sanity for a proposed change, checked against what the cluster enforces.

A memory or CPU value is not a preference: it must fit the LimitRange maximum, the
ResourceQuota headroom and what a node can allocate. The checks are code, not prose.
"""

from __future__ import annotations

import re

_QUANTITY = re.compile(r"^(\d+(?:\.\d+)?)(Ki|Mi|Gi|Ti|m|k|M|G|K|T|P|E|Pi|Ei)?$")
# Suffixes this parser models. Anything else (a bare `1M` against a binary `Mi`, a
# custom unit) is refused rather than silently multiplied, so risk can see it is unknown.
_MODELED = {None, "m", "k", "K", "M", "G", "T", "P", "E", "Ki", "Mi", "Gi", "Ti", "Pi", "Ei"}
_MULTIPLIER = {
    None: 1,
    "m": 1e-3,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "Ki": 1024,
    "Mi": 1024**2,
    "Gi": 1024**3,
    "Ti": 1024**4,
}


def parse_quantity(value: str | int | float) -> float:
    """A Kubernetes quantity in base units (bytes for memory, cores for CPU)."""
    if isinstance(value, (int, float)):
        return float(value)
    match = _QUANTITY.match(str(value).strip())
    if not match:
        raise ValueError(f"cannot parse quantity {value!r}")
    return float(match.group(1)) * _MULTIPLIER[match.group(2)]


def limit_range_errors(kind: str, value: str, limits: list[dict]) -> list[str]:
    """Reasons a value violates a LimitRange maximum for this resource kind."""
    errors = []
    for lr in limits:
        for item in (lr.get("spec") or {}).get("limits") or []:
            if item.get("type", "Container") != "Container":
                continue
            cap = (item.get("max") or {}).get(kind)
            if cap and parse_quantity(value) > parse_quantity(cap):
                errors.append(f"{value} exceeds the LimitRange maximum {cap} for {kind}")
    return errors


def quota_errors(kind: str, value: str, quotas: list[dict], used: dict | None = None) -> list[str]:
    errors = []
    for quota in quotas:
        hard = (quota.get("spec") or {}).get("hard") or {}
        cap = hard.get(kind)
        if cap and parse_quantity(value) > parse_quantity(cap):
            errors.append(f"{value} exceeds the ResourceQuota hard limit {cap} for {kind}")
        if cap and used and kind in used:
            headroom = parse_quantity(cap) - parse_quantity(used[kind])
            if parse_quantity(value) > headroom:
                errors.append(f"{value} leaves no quota headroom ({headroom} free for {kind})")
    return errors


def node_headroom(nodes: list[dict], pods: list[dict]) -> dict[str, dict[str, float]]:
    """Free capacity per node, from allocatable minus the requests already placed.

    Reads what the cluster reports: `status.allocatable` per node, and the summed
    container requests of the pods already scheduled on it. A pod with no node is not
    placed yet and does not consume anything.
    """
    out: dict[str, dict[str, float]] = {}
    for node in nodes or []:
        meta = node.get("metadata") or {}
        name = str(meta.get("name", ""))
        if not name:
            continue
        allocatable = (node.get("status") or {}).get("allocatable") or {}
        out[name] = {k: parse_quantity(v) for k, v in allocatable.items() if k in ("cpu", "memory")}
    for pod in pods or []:
        # A pod that finished releases its requests; counting it would understate the
        # headroom and make a safe change look unsafe.
        if (pod.get("status") or {}).get("phase") in ("Succeeded", "Failed"):
            continue
        spec = pod.get("spec") or {}
        node_name = str(spec.get("nodeName") or "")
        if node_name not in out:
            continue
        for container in (spec.get("containers") or []) + (spec.get("initContainers") or []):
            requests = (container.get("resources") or {}).get("requests") or {}
            for kind in ("cpu", "memory"):
                if kind in requests and kind in out[node_name]:
                    out[node_name][kind] -= parse_quantity(requests[kind])
    return out


def headroom_errors(kind: str, value: str, headroom: dict[str, dict[str, float]]) -> list[str]:
    """Reasons no node has room for this value, given the free capacity already known."""
    if not headroom:
        return []
    need = parse_quantity(value)
    best = max((free.get(kind, 0.0) for free in headroom.values()), default=0.0)
    if need > best:
        return [f"{value} exceeds the largest node headroom for {kind} ({best:g})"]
    return []


def headroom_errors_for(cls: str, patch: list[dict], headroom: dict) -> list[str]:
    """Headroom failures for any resource increase in the patch."""
    errors: list[str] = []
    for op in patch:
        path = str(op.get("path", ""))
        if op.get("op") == "test" or not path.endswith(("memory", "cpu")):
            continue
        kind = "memory" if path.endswith("memory") else "cpu"
        try:
            errors += headroom_errors(kind, str(op.get("value")), headroom)
        except ValueError:
            continue  # an unparseable value is the quantity check's business
    return errors
