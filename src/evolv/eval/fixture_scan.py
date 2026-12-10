"""What a recorded fixture must never contain, checked before it is written and after.

A fixture is cluster data committed to git, so the rules are the same ones the broker
enforces at runtime, applied at the other end: no credential shapes, no Secret or
ConfigMap objects, no env, data or stringData payloads, and no
`kubectl.kubernetes.io/last-applied-configuration`, which carries a whole manifest
verbatim and is never needed to classify anything.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SHAPES: dict[str, re.Pattern[str]] = {
    "openai-key": re.compile(r"sk-[A-Za-z0-9]{16,}"),
    "github-pat": re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    "github-token": re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    "aws-key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "slack-token": re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "private-key": re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
    "bearer": re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}"),
}

# Kinds that carry payloads rather than shape, and kinds a chaos scenario never creates.
FORBIDDEN_KINDS = frozenset(
    {"Secret", "ConfigMap", "ServiceAccount", "ClusterRole", "ClusterRoleBinding"}
)

# Fields whose value is the payload. A detail line never needs any of them, and an
# `env` list is where a credential hides in a pod spec.
FORBIDDEN_FIELDS = frozenset(
    {
        "env",
        "envFrom",
        "data",
        "stringData",
        "value",
        "valueFrom",
        "last-applied-configuration",
        "secretName",
        "secretRef",
        "password",
        "token",
    }
)


def problems(payload: Any) -> list[str]:
    """Everything wrong with a fixture, as `where: what` lines. Empty means clean."""
    found: list[str] = []

    def walk(node: Any, where: str) -> None:
        if isinstance(node, dict):
            kind = node.get("kind")
            if isinstance(kind, str) and kind in FORBIDDEN_KINDS:
                found.append(f"{where}: carries a {kind}")
            for key, value in node.items():
                if key in FORBIDDEN_FIELDS:
                    found.append(f"{where}: has a {key} field")
                if key == "annotations" and isinstance(value, dict):
                    for name in value:
                        if name.endswith("last-applied-configuration"):
                            found.append(f"{where}: has {name}")
                walk(value, f"{where}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{where}[{index}]")
        elif isinstance(node, str):
            for name, pattern in SHAPES.items():
                if pattern.search(node):
                    found.append(f"{where}: looks like a {name}")

    walk(payload, "fixture")
    return found


def problems_in_file(path: Path) -> list[str]:
    """The same check for a fixture already on disk, by text then by structure."""
    text = path.read_text()
    found = [f"{name} shape in the file" for name, rx in SHAPES.items() if rx.search(text)]
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return [*found, f"not valid JSON: {exc}"]
    return [*found, *problems(payload)]
