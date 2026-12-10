"""Per-cluster policy loaded from files, never from the prompt."""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

Tier = Literal["local", "nonprod", "prod"]
Egress = Literal["allow", "local_only"]


def allows_mutation(tier: str) -> bool:
    """Only a local cluster may carry the mutation-heavy helpers (the chaos lab).

    The tier is the operator's promise about who else uses this cluster; a lab
    fixture deletes namespaces, so it never runs anywhere but on tier local.
    """
    return tier == "local"


@dataclass(frozen=True)
class ClusterPolicy:
    tier: Tier = "nonprod"
    llm_egress: Egress = "allow"
    namespaces_deny: tuple[str, ...] = ()
    require_typed_confirm: bool = False
    read_configmaps: bool = True
    extra_api_groups: tuple[str, ...] = ()
    max_steps: int = 12
    max_tokens: int = 150_000
    wall_clock_s: int = 600
    # How long a pod may be starting before an unmet readiness probe is a fault, and how
    # long it may be Terminating before a stuck finalizer is. A slow cluster wants both
    # longer; a tight one wants them shorter. Defaults live in the scanner.
    startup_grace_s: int = 120
    terminating_grace_s: int = 60


@dataclass(frozen=True)
class Policy:
    clusters: tuple[tuple[dict, ClusterPolicy], ...] = ()
    defaults: ClusterPolicy = field(default_factory=ClusterPolicy)

    def for_context(self, context: str) -> ClusterPolicy:
        """First matching rule wins; unmatched contexts get defaults."""
        for match, pol in self.clusters:
            if "context" in match and match["context"] == context:
                return pol
            if "context_glob" in match and fnmatch.fnmatch(context, match["context_glob"]):
                return pol
        return self.defaults

    def egress_allowed(self, context: str) -> bool:
        return self.for_context(context).llm_egress == "allow"


def _parse_cluster_policy(raw: dict) -> ClusterPolicy:
    known = {k: v for k, v in raw.items() if k in ClusterPolicy.__dataclass_fields__}
    for seq_key in ("namespaces_deny", "extra_api_groups"):
        if seq_key in known:
            known[seq_key] = tuple(known[seq_key])
    return ClusterPolicy(**known)


def parse_policy(data: dict | None) -> Policy:
    data = data or {}
    rules = []
    for entry in data.get("clusters") or []:
        match = entry.get("match") or {}
        rules.append((match, _parse_cluster_policy(entry)))
    return Policy(clusters=tuple(rules), defaults=_parse_cluster_policy(data.get("defaults") or {}))


def load_policy(path: Path) -> Policy:
    if not path.exists():
        return parse_policy(None)
    return parse_policy(yaml.safe_load(path.read_text()) or {})
