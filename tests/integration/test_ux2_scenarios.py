"""Graph-level UX-2 scenarios: the fix is proposed after validation and decides the status.

These run the whole graph with state-keyed fakes, so they prove the ordering, not just
that resolve_status works in isolation.
"""

from pathlib import Path

import pytest

from evolv.graph.builder import build_graph
from tests.conftest import FakeLLM, FakeRuntime

DEPLOY = {
    "kind": "Deployment",
    "apiVersion": "apps/v1",
    "metadata": {"name": "hog", "namespace": "default", "resourceVersion": "48213"},
    "spec": {
        "template": {
            "spec": {
                "containers": [
                    {
                        "name": "hog",
                        "image": "busybox:1.36.1-broken-tag",
                        "resources": {"limits": {"memory": "32Mi"}},
                    }
                ]
            }
        }
    },
}


def _plan() -> dict:
    return {
        "hypotheses": [
            {"statement": "the pod is unhealthy", "falsifying_check": "read it"}
        ],
        "next_calls": [
            {"tier": "T0", "tool": "pods_list", "args": {"namespace": "default"}}
        ],
        "capability_gap": "",
    }


def _rca(cls: str, resource: str, detail: str) -> dict:
    return {
        "summary": f"{cls} on {resource}",
        "root_cause": {"cls": cls, "resource": resource, "detail": detail},
        "evidence_ids": ["E2"],
        "suggested_fix": {"description": "see the proposal"},
        "status": "conclusive",
    }


class _Cluster(FakeRuntime):
    """FakeRuntime that answers a single-object read with a Deployment."""

    def __init__(self, tmp_path, llm, obj):
        super().__init__(tmp_path, llm)
        self.obj = obj

    async def fetch(self, path):
        segments = [s for s in path.split("/") if s]
        if len(segments) >= 2 and segments[-2] in (
            "pods",
            "networkpolicies",
            "services",
            "deployments",
            "statefulsets",
            "daemonsets",
            "configmaps",
        ):
            return self.obj
        return await super().fetch(path)


@pytest.mark.parametrize(
    "cls, resource, proposal, want",
    [
        # crash_oom: a patch that applies lifts the cap to conclusive
        (
            "crash_oom",
            "pods/web-abc",
            {
                "kind": "patch",
                "patch_type": "json_patch",
                "patch": [
                    {
                        "op": "replace",
                        "path": "/spec/template/spec/containers/0/resources/limits/memory",
                        "value": "128Mi",
                    }
                ],
                "derivation": "peak 31Mi at kill, 4x headroom [E2]",
                "evidence_ids": ["E2"],
                "verify": ["kubectl patch deployment/hog -n default --dry-run=server"],
                "rollback": ["kubectl rollout undo deployment/hog -n default"],
            },
            "conclusive",
        ),
        # image_pull: an enumerated operator action is the one non-patch path
        (
            "image_pull",
            "pods/web-abc",
            {
                "kind": "operator_action",
                "operator_action": "rotate_credential",
                "operator_steps": ["refresh the image pull secret"],
                "derivation": "the tag does not exist and the pull secret is stale [E2]",
                "evidence_ids": ["E2"],
            },
            "conclusive",
        ),
        # scheduling_taint: a free-text suggestion is not a fix
        (
            "scheduling_taint",
            "pods/web-abc",
            {
                "kind": "patch",
                "patch_type": "json_patch",
                "patch": [
                    {
                        "op": "replace",
                        "path": "/spec/template/spec/nodeSelector",
                        "value": {"disk": "ssd"},
                    }
                ],
                "derivation": "the node carries a taint [E2]",
                "evidence_ids": ["E2"],
            },
            "likely",
        ),
    ],
)
async def test_a_scenario_reaches_its_expected_status(
    tmp_path, monkeypatch, cls, resource, proposal, want
):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    llm = FakeLLM(
        {
            "Symptom: pods failing": [_plan()] * 4,
            "Return JSON only, matching this schema": [
                _rca(cls, resource, "web-abc is crash_oom")
            ],
            "Root cause:": [proposal],
            "": [_rca(cls, resource, "web-abc is crash_oom")] * 6,
        }
    )
    deps = _Cluster(Path(tmp_path), llm, DEPLOY)
    graph = build_graph(deps, checkpointer=deps.checkpointer)
    out = await graph.ainvoke(
        {"context": "minikube", "namespace": "default", "symptom": "pods failing"},
        {"configurable": {"thread_id": f"t:{cls}"}},
        durability="sync",
    )
    rca = out.get("rca") or {}
    assert rca.get("status") == want, rca.get("status_reasons")
    if want == "conclusive":
        assert (out.get("fix") or {}).get("validated") is True
    else:
        assert rca.get("status_reasons"), "a capped status names why"
