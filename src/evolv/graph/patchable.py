"""Where a fix may touch an object, per failure class, and what it may never do there.

Spec v3.1 §5.2 and the PR #15 review. Two layers:

- an allowlist of paths per class, resolved per controller kind (a Deployment's
  containers live under `spec/template/spec`, a CronJob's under `jobTemplate`);
- denylists inside those paths, for the edits that would "fix" a symptom by removing
  a control: hostPath volumes, runtime sockets, wildcard tolerations, allow-all network
  policy rules, image repository changes, replicas to zero.
"""

from __future__ import annotations

MAX_PATCH_OPS = 12

# Class -> path prefixes, relative to the object. `*` matches one path segment (a
# container index). Resolved per kind by `prefixes_for`.
PATCHABLE: dict[str, tuple[str, ...]] = {
    "crash_oom": ("/spec/template/spec/containers/*/resources",),
    "crash_exit": (
        "/spec/template/spec/containers/*/env",
        "/spec/template/spec/containers/*/envFrom",
    ),
    "image_pull": (
        "/spec/template/spec/containers/*/image",
        "/spec/template/spec/initContainers/*/image",
        "/spec/template/spec/imagePullSecrets",
    ),
    "config_missing_reference": (
        "/spec/template/spec/containers/*/env",
        "/spec/template/spec/containers/*/envFrom",
        "/spec/template/spec/containers/*/volumeMounts",
        "/spec/template/spec/volumes",
    ),
    "scheduling_resources": (
        "/spec/template/spec/containers/*/resources",
        "/spec/template/spec/nodeSelector",
        "/spec/template/spec/tolerations",
        "/spec/replicas",
    ),
    "scheduling_taint": (
        "/spec/template/spec/tolerations",
        "/spec/template/spec/nodeSelector",
    ),
    "scheduling_pvc": (
        "/spec/template/spec/volumes",
        "/spec/template/spec/containers/*/volumeMounts",
    ),
    "volume_mount": (
        "/spec/template/spec/volumes",
        "/spec/template/spec/containers/*/volumeMounts",
    ),
    "network_selector": ("/spec/selector", "/spec/ports"),
    "network_policy": ("/spec/ingress", "/spec/egress", "/spec/podSelector"),
    "ingress_backend": ("/spec/rules", "/spec/tls", "/spec/defaultBackend"),
    "probe": (
        "/spec/template/spec/containers/*/readinessProbe",
        "/spec/template/spec/containers/*/livenessProbe",
        "/spec/template/spec/containers/*/startupProbe",
    ),
    "quota": ("/spec/hard",),
    "limits_rejected": ("/spec/limits",),
    # A restart is not a fix for a stuck rollout: only unpausing is a patch, and the
    # class's default proposal is `rollout undo` as an operator action.
    "rollout_stuck": ("/spec/paused",),
    "autoscaling": ("/spec/minReplicas", "/spec/maxReplicas", "/spec/metrics"),
    "init_stuck": (
        "/spec/template/spec/initContainers/*/command",
        "/spec/template/spec/initContainers/*/args",
    ),
    "pdb_blocking": ("/spec/minAvailable", "/spec/maxUnavailable"),
}

# Classes whose default proposal is an operator action rather than a patch.
OPERATOR_FIRST: dict[str, str] = {
    "rollout_stuck": "restart_controller",  # the command is `kubectl rollout undo`
}

# Classes whose fix changes policy someone else owns: always high risk, approver needed.
APPROVER_REQUIRED = frozenset(
    {"quota", "limits_rejected", "pdb_blocking", "network_policy"}
)

# Container-spec roots by controller kind. A Pod's own spec is mostly immutable, so a
# Pod-rooted finding is resolved to its owning controller before a patch is proposed.
SPEC_ROOTS: dict[str, str] = {
    "Deployment": "/spec/template/spec",
    "ReplicaSet": "/spec/template/spec",
    "StatefulSet": "/spec/template/spec",
    "DaemonSet": "/spec/template/spec",
    "Job": "/spec/template/spec",
    "CronJob": "/spec/jobTemplate/spec/template/spec",
}


def prefixes_for(cls: str, kind: str = "Deployment") -> tuple[str, ...]:
    """The class's allowed prefixes, with the container root resolved for the kind."""
    root = SPEC_ROOTS.get(kind)
    out = []
    for prefix in PATCHABLE.get(cls, ()):
        if root and prefix.startswith("/spec/template/spec"):
            out.append(root + prefix[len("/spec/template/spec") :])
        else:
            out.append(prefix)
    return tuple(out)


def path_allowed(cls: str, path: str, kind: str = "Deployment") -> bool:
    for prefix in prefixes_for(cls, kind):
        head, _, tail = prefix.partition("*")
        if not tail:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        elif path.startswith(head) and tail in path[len(head) :]:
            return True
    return False


def denied_value(path: str, value: object) -> list[str]:
    """Denylists inside allowed paths: edits that remove a control, not a fault."""
    import json

    text = json.dumps(value, default=str)
    reasons: list[str] = []
    if path.endswith("/volumes") or "/volumes/" in path:
        if "hostPath" in text:
            reasons.append("hostPath volumes are never proposed: they mount the node")
        if "docker.sock" in text or "containerd.sock" in text or "/var/run/" in text:
            reasons.append("container runtime sockets are never mounted")
    if (
        path.endswith("/tolerations")
        and "Exists" in text
        and '"key": ""' in text.replace(" ", " ")
    ):
        reasons.append("a wildcard toleration removes scheduling constraints")
    if path.startswith("/spec/ingress") or path.startswith("/spec/egress"):
        compact = "".join(text.split())
        if (
            '"from":[{}]' in compact
            or '"to":[{}]' in compact
            or compact in ("[{}]", "{}")
        ):
            reasons.append("an allow-all network policy rule removes the control")
        if "0.0.0.0/0" in text:
            reasons.append("a 0.0.0.0/0 rule allows every source or destination")
    if path.endswith("/image"):
        # A tag or digest change keeps the registry and repository; a bare repository
        # (no tag, no digest) changes which image is pulled, which is not a fix.
        has_tag = ":" in text.rsplit("/", 1)[-1]
        if "@" not in text and not has_tag:
            reasons.append(
                "an image fix changes the tag or digest, never the repository"
            )
    if path.endswith("/replicas"):
        try:
            n = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            reasons.append("replicas must be an integer")
        else:
            if n <= 0:
                reasons.append("scaling to zero takes the workload down")
    return reasons


def risk_for(cls: str, path: str) -> tuple[str, str]:
    """(risk, note) for a class's proposal. Policy changes are high risk."""
    if cls in APPROVER_REQUIRED:
        return "high", "changes policy someone else owns: an approver must confirm"
    if cls == "image_pull":
        return "medium", "an image change needs a pull from the registry"
    return "low", ""
