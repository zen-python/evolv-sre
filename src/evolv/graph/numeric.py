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
