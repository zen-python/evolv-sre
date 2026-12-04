"""Who owns an object: Helm, Argo CD or Flux, from labels and annotations.

A live patch to a GitOps-managed object will be reverted, so the report says so. The
source path is never invented: when it is not in the labels, the banner says unknown.
"""

from __future__ import annotations


def detect(obj: dict) -> dict:
    meta = obj.get("metadata") or {}
    labels = {str(k).lower(): str(v) for k, v in (meta.get("labels") or {}).items()}
    ann = {str(k).lower(): str(v) for k, v in (meta.get("annotations") or {}).items()}
    if labels.get("app.kubernetes.io/managed-by") == "Helm" or any(
        k.startswith("meta.helm.sh/") for k in ann
    ):
        release = ann.get("meta.helm.sh/release-name", "unknown")
        return {
            "managed_by": "helm",
            "banner": f"Managed by Helm (release {release}): edit the chart values; a live "
            "patch will be reverted",
        }
    tracked = "argocd.argoproj.io/tracking-id" in ann
    labelled = (
        labels.get("app.kubernetes.io/instance")
        and "argocd.argoproj.io/instance" in labels
    )
    if tracked or labelled:
        app = ann.get("argocd.argoproj.io/tracking-id") or labels.get(
            "argocd.argoproj.io/instance", "?"
        )
        return {
            "managed_by": "argocd",
            "banner": f"Managed by Argo CD ({app}): commit to the manifest repo; a live patch "
            "will be reverted",
        }
    if labels.get("kustomize.toolkit.fluxcd.io/name") or ann.get(
        "kustomize.toolkit.fluxcd.io/name"
    ):
        name = labels.get(
            "kustomize.toolkit.fluxcd.io/name",
            ann.get("kustomize.toolkit.fluxcd.io/name", "?"),
        )
        return {
            "managed_by": "flux",
            "banner": f"Managed by Flux ({name}): edit the source repo; a live patch will be "
            "reverted",
        }
    return {"managed_by": None, "banner": None}
