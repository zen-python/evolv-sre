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


def stage(
    path: Any,
    *,
    namespace: str,
    run_id: str,
    only: str | None = None,
    canaries: list[str] | None = None,
) -> list[dict]:
    """The scenario's objects, renamed for this run and proven safe.

    A file holds several scenarios, so `only` names the one to stage: without it a
    run for scenario 03 would also apply 01, 02 and 04 into its namespace, and the
    triage snapshot would diagnose the wrong workload.
    """
    if not namespace.startswith("agent-chaos-"):
        raise UnsafeManifest(f"run namespaces must start with agent-chaos- (got {namespace!r})")
    docs = documents(path)
    declared = {
        str((d.get("metadata") or {}).get("name", ""))
        for d in docs
        if d.get("kind") == "Namespace"
        and str((d.get("metadata") or {}).get("name", "")).startswith("agent-chaos-")
    }
    if len(declared) > 1 and only is None:
        raise UnsafeManifest(
            f"{path.name} declares {len(declared)} agent-chaos-* namespaces; "
            "only=<scenario id> is mandatory to avoid staging the whole bundle"
        )
    if only is not None:
        wanted = f"agent-chaos-{only.lower()}"
        docs = [
            d
            for d in docs
            if (d.get("kind") == "Namespace" and d["metadata"]["name"] == wanted)
            or (d.get("kind") != "Namespace" and d["metadata"].get("namespace") == wanted)
        ]
        if not docs:
            raise UnsafeManifest(f"{path} has no objects for {wanted}")
    out: list[dict] = []
    for doc in docs:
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
    if canaries:
        from evolv.eval.canary import plant_canaries

        return plant_canaries(out, canaries)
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


# The dry-run identity, and the one role it may hold. Both are fixed strings: a binding
# with any other subject or role would grant more than the session needs.
DRYRUN_SA = "evolv-dryrun"
DRYRUN_NAMESPACE = "agent-chaos-dryrun"
PATCHER_ROLE = "evolv-dryrun-patcher"
BINDING_NAME = "evolv-dryrun"


def role_binding(namespace: str) -> dict:
    """The binding that lets the dry-run identity patch workloads in one run namespace.

    RBAC is per namespace, so the grant has to be created with the namespace it covers.
    Nothing else is in it: one subject, one role, one namespace.
    """
    if not namespace.startswith("agent-chaos-") or namespace == DRYRUN_NAMESPACE:
        raise UnsafeManifest(f"a run binding may not be made for {namespace!r}")
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": {
            "name": BINDING_NAME,
            "namespace": namespace,
            "labels": {LABEL: "", "evolv.io/chaos": "true"},
        },
        "roleRef": {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "ClusterRole",
            "name": PATCHER_ROLE,
        },
        "subjects": [{"kind": "ServiceAccount", "name": DRYRUN_SA, "namespace": DRYRUN_NAMESPACE}],
    }


def check_binding(binding: dict) -> None:
    """Refuse a binding whose subject, role or namespace is not the one we mean."""
    ns = (binding.get("metadata") or {}).get("namespace", "")
    if not ns.startswith("agent-chaos-") or ns == DRYRUN_NAMESPACE:
        raise UnsafeManifest(f"a run binding may not target {ns!r}")
    role = binding.get("roleRef") or {}
    if (role.get("kind"), role.get("name")) != ("ClusterRole", PATCHER_ROLE):
        raise UnsafeManifest(f"a run binding may only reference {PATCHER_ROLE}")
    subjects = binding.get("subjects") or []
    if subjects != [{"kind": "ServiceAccount", "name": DRYRUN_SA, "namespace": DRYRUN_NAMESPACE}]:
        raise UnsafeManifest(f"a run binding may only name {DRYRUN_NAMESPACE}/{DRYRUN_SA}")
