"""Where a fix may touch an object, per failure class.

Spec v3.1 §5.2. A patch is a proposal, so the guardrail is structural: the JSON Patch
paths must fall under one of the class's prefixes, never exceed the size cap, and
never touch metadata beyond labels and annotations the class allows.
"""

from __future__ import annotations

MAX_PATCH_OPS = 12

# Container paths are written relative to /spec/template/spec/containers/<i> and are
# matched by suffix, so any container index is covered.
PATCHABLE: dict[str, tuple[str, ...]] = {
    "crash_oom": ("/spec/template/spec/containers/*/resources",),
    "crash_exit": (
        "/spec/template/spec/containers/*/command",
        "/spec/template/spec/containers/*/args",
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
    "quota": ("/spec/hard"),
    "limits_rejected": ("/spec/limits"),
    "rollout_stuck": ("/spec/paused", "/spec/template/metadata/labels"),
    "autoscaling": ("/spec/minReplicas", "/spec/maxReplicas", "/spec/metrics"),
    "init_stuck": (
        "/spec/template/spec/initContainers/*/command",
        "/spec/template/spec/initContainers/*/args",
    ),
    "pdb_blocking": ("/spec/minAvailable", "/spec/maxUnavailable"),
}

# Labels and annotations a class may set; anything else under metadata is refused.
METADATA_LABELS: dict[str, tuple[str, ...]] = {
    "rollout_stuck": ("/spec/template/metadata/labels/restartedAt",),
    "probe": ("/spec/template/metadata/annotations/checkov.io~1skip",),
}


def allowed_paths(cls: str) -> tuple[str, ...]:
    """Every path prefix a class may patch; unknown classes may patch nothing."""
    return PATCHABLE.get(cls, ())


def path_allowed(cls: str, path: str) -> bool:
    for prefix in (*allowed_paths(cls), *METADATA_LABELS.get(cls, ())):
        head, _, tail = prefix.partition("*")
        if not tail:
            if path == prefix or path.startswith(prefix + "/"):
                return True
        elif path.startswith(head) and tail in path[len(head) :]:
            return True
    return False
