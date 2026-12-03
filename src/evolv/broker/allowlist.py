"""What the broker will ever forward. Deny by default, GET only."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Core group resources readable by the agent (Secrets deliberately absent).
CORE_ALLOWED = {
    "pods",
    "pods/log",
    "services",
    "endpoints",
    "endpointslices",
    "events",
    "namespaces",
    "nodes",
    "persistentvolumeclaims",
    "persistentvolumes",
    "resourcequotas",
    "limitranges",
    "serviceaccounts",
    "configmaps",
}
GROUP_ALLOWED = {
    "apps",
    "batch",
    "autoscaling",
    "policy",
    "networking.k8s.io",
    "events.k8s.io",
    "discovery.k8s.io",
    "storage.k8s.io",
    "metrics.k8s.io",
    "apiextensions.k8s.io",
}
DENIED_RESOURCES = {"secrets", "serviceaccounts/token"}
DENIED_SUBRESOURCES = {"exec", "attach", "portforward", "proxy", "token", "eviction", "scale"}

_PATH = re.compile(
    r"^/(?:api/v1|apis/(?P<group>[^/]+)/(?P<version>[^/]+))"
    r"(?:/namespaces/(?P<ns>[^/]+))?"
    r"/(?P<resource>[a-z0-9]+)"
    r"(?:/(?P<name>[^/]+)(?:/(?P<sub>[a-z]+))?)?$"
)


@dataclass(frozen=True)
class Target:
    group: str
    resource: str
    sub: str | None

    @property
    def key(self) -> str:
        return f"{self.group}/{self.resource}" + (f"/{self.sub}" if self.sub else "")


class Denied(Exception):
    pass


def parse_path(path: str) -> Target:
    m = _PATH.match(path.split("?")[0])
    if not m:
        raise Denied(f"path not in the allowed shape: {path}")
    group = m.group("group") or ""
    resource = m.group("resource")
    name = m.group("name")
    sub = m.group("sub")
    if resource in DENIED_RESOURCES or (sub and f"{resource}/{sub}" in DENIED_RESOURCES):
        raise Denied(f"resource denied: {resource}")
    if sub and sub in DENIED_SUBRESOURCES:
        raise Denied(f"subresource denied: {sub}")
    # Only pods/log is readable, and only on a named pod. Anything else,
    # including a bare "/pods/exec" where the subresource sits in the name slot,
    # is refused.
    if resource == "pods" and name in DENIED_SUBRESOURCES:
        raise Denied(f"subresource denied: pods/{name}")
    if sub and not (group == "" and resource == "pods" and sub == "log"):
        raise Denied(f"subresource denied: {resource}/{sub}")
    if sub == "log" and not name:
        raise Denied("pods/log needs a pod name")
    return Target(group, resource, sub)


def check(path: str, *, extra_groups: tuple[str, ...] = (), read_configmaps: bool = True) -> Target:
    target = parse_path(path)
    if target.group == "":
        if target.resource not in CORE_ALLOWED:
            raise Denied(f"core resource not allowed: {target.resource}")
        if target.resource == "configmaps" and not read_configmaps:
            raise Denied("configmaps disabled by policy")
    elif target.group in GROUP_ALLOWED or target.group in extra_groups:
        pass
    else:
        raise Denied(f"api group not allowed: {target.group}")
    return target


def _covers(declared: str, requested: str) -> bool:
    """A declaration covers a request when it is the collection path or the exact object."""
    return requested == declared or requested.startswith(declared.rstrip("/") + "/")


def check_tool_scope(path: str, declared: list[str]) -> None:
    """A promoted tool may only reach the API calls its manifest declares."""
    parse_path(path)
    for entry in declared:
        parts = entry.split()
        if len(parts) != 2 or parts[0] != "GET":
            continue
        decl = parts[1].split("?")[0]
        if decl == path.split("?")[0] or _covers(decl, path.split("?")[0]):
            return
    raise Denied(f"tool did not declare {path}")
