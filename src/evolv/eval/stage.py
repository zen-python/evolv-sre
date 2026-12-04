"""Stage a chaos scenario in a fresh, labelled namespace.

Every object in the scenario file is renamed structurally — the namespace on each
object, its name if it is the Namespace itself — and checked before anything is
applied: no cluster-scoped object, nothing outside the run's namespace, no Namespace,
ClusterRole, ClusterRoleBinding, CRD or webhook configuration, and every object
carries the run label. String replacement is never used: a name that happens to look
like the old one must not be rewritten by accident.
"""

from __future__ import annotations

import copy
import subprocess
from typing import Any

import yaml

from evolv.eval.cleanup import LABEL

# The scenario's own Namespace is expected and is staged as the run's namespace. What
# may never appear is any other cluster-wide object: a role, a binding, a CRD, a
# webhook, a node or a storage class would reach past the run.
DENIED_KINDS = frozenset(
    {
        "ClusterRole",
        "ClusterRoleBinding",
        "CustomResourceDefinition",
        "ValidatingWebhookConfiguration",
        "MutatingWebhookConfiguration",
    }
)
# Kinds that exist outside a namespace: a scenario may never carry one.
CLUSTER_SCOPED = DENIED_KINDS | frozenset(
    {"Node", "PersistentVolume", "StorageClass", "PriorityClass", "APIService"}
)


class UnsafeManifest(ValueError):
    pass


def documents(path: Any) -> list[dict]:
    return [d for d in yaml.safe_load_all(path.read_text()) if d]


def stage(path: Any, *, namespace: str, run_id: str) -> list[dict]:
    """The scenario's objects, renamed for this run and proven safe."""
    if not namespace.startswith("agent-chaos-"):
        raise UnsafeManifest(f"run namespaces must start with agent-chaos- (got {namespace!r})")
    out: list[dict] = []
    for doc in documents(path):
        obj = copy.deepcopy(doc)
        kind = str(obj.get("kind", ""))
        meta = obj.setdefault("metadata", {})
        if kind in CLUSTER_SCOPED:
            raise UnsafeManifest(f"a scenario may not carry a {kind}")
        if kind == "Namespace":
            # Only the scenario's own namespace, and it becomes the run's namespace.
            if not str(meta.get("name", "")).startswith("agent-chaos-"):
                name = meta.get("name")
                raise UnsafeManifest(f"a Namespace must be agent-chaos-* (got {name!r})")
            meta["name"] = namespace
            labels = meta.setdefault("labels", {})
            labels[LABEL] = run_id
            labels["evolv.io/chaos"] = "true"
            out.append(obj)
            continue
        original_ns = str(meta.get("namespace", ""))
        if not original_ns.startswith("agent-chaos-"):
            raise UnsafeManifest(
                f"{kind}/{meta.get('name')} is not in an agent-chaos-* namespace ({original_ns!r})"
            )
        meta["namespace"] = namespace
        labels = meta.setdefault("labels", {})
        labels[LABEL] = run_id
        labels["evolv.io/chaos"] = "true"
        out.append(obj)
    if not out:
        raise UnsafeManifest(f"{path} has no objects")
    return out


def apply_argv(context: str, manifest: dict) -> list[str]:
    """Apply from an argv list, the manifest on stdin: no shell, nothing interpolated."""
    import json

    return ["kubectl", "--context", context, "apply", "-f", "-", json.dumps(manifest)]


def apply_all(context: str, manifests: list[dict], run: Any = None, cleanup: Any = None) -> None:
    """Apply in order; on a failure, clean up what was already applied."""
    runner = run or (
        lambda a: subprocess.run(a[:-1], input=a[-1], capture_output=True, text=True, check=False)
    )
    applied: list[dict] = []
    try:
        for manifest in manifests:
            proc = runner(apply_argv(context, manifest))
            if getattr(proc, "returncode", 1) != 0:
                name = manifest.get("metadata", {}).get("name")
                kind = manifest.get("kind")
                raise RuntimeError(
                    f"apply failed for {kind}/{name}: {getattr(proc, 'stderr', '')[:300]}"
                )
            applied.append(manifest)
    except Exception:
        if cleanup is not None:
            cleanup(applied)
        raise
