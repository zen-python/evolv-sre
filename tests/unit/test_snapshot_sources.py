"""The snapshot sees what a scanner needs, and one forbidden kind does not blind it."""

from evolv.graph.triage import Snapshot, triage_snapshot


def _pod(name, owner_kind="ReplicaSet", owner="web-6f9c", uid=None):
    return {
        "metadata": {
            "name": name,
            "uid": uid or f"uid-{name}",
            "labels": {"app": "web"},
            "ownerReferences": [
                {"kind": owner_kind, "name": owner, "uid": f"uid-{owner}", "controller": True}
            ],
        },
        "spec": {"nodeName": "node-1"},
        "status": {
            "phase": "Running",
            "startTime": "2026-03-01T00:00:00Z",
            "containerStatuses": [{"ready": True, "restartCount": 0}],
        },
    }


FIXTURE = {
    "/api/v1/namespaces/ns/pods": {"items": [_pod("web-6f9c-abc")]},
    "/apis/apps/v1/namespaces/ns/statefulsets": {"items": []},
    "/apis/apps/v1/namespaces/ns/daemonsets": {"items": []},
    "/apis/apps/v1/namespaces/ns/replicasets": {
        "items": [
            {
                "metadata": {
                    "name": "web-6f9c",
                    "uid": "uid-web-6f9c",
                    "ownerReferences": [
                        {"kind": "Deployment", "name": "web", "uid": "uid-web", "controller": True}
                    ],
                },
                "spec": {"replicas": 1},
                "status": {"readyReplicas": 1, "availableReplicas": 1},
            }
        ]
    },
    "/api/v1/namespaces/ns/services": {
        "items": [
            {
                "metadata": {"name": "web", "uid": "uid-svc"},
                "spec": {"selector": {"app": "web"}, "ports": [{"port": 80, "targetPort": 8080}]},
            }
        ]
    },
    "/apis/networking.k8s.io/v1/namespaces/ns/ingresses": {
        "items": [
            {
                "metadata": {"name": "web", "uid": "uid-ing"},
                "spec": {
                    "rules": [
                        {
                            "http": {
                                "paths": [
                                    {
                                        "backend": {
                                            "service": {"name": "web", "port": {"number": 8080}}
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                },
                "status": {"loadBalancer": {"ingress": [{"ip": "10.0.0.9"}]}},
            }
        ]
    },
    "/apis/autoscaling/v2/namespaces/ns/horizontalpodautoscalers": {
        "items": [
            {
                "metadata": {"name": "web", "uid": "uid-hpa"},
                "spec": {"scaleTargetRef": {"kind": "Deployment", "name": "web"}},
                "status": {
                    "currentReplicas": 1,
                    "desiredReplicas": 1,
                    "conditions": [
                        {
                            "type": "ScalingActive",
                            "status": "False",
                            "reason": "FailedGetResourceMetric",
                        }
                    ],
                },
            }
        ]
    },
    "/apis/networking.k8s.io/v1/namespaces/ns/networkpolicies": {"items": []},
    "/apis/policy/v1/namespaces/ns/poddisruptionbudgets": {
        "items": [
            {
                "metadata": {"name": "web", "uid": "uid-pdb"},
                "status": {"disruptionsAllowed": 0, "currentHealthy": 0, "desiredHealthy": 1},
            }
        ]
    },
    "/apis/batch/v1/namespaces/ns/jobs": {
        "items": [
            {
                "metadata": {"name": "migrate", "uid": "uid-job"},
                "status": {
                    "failed": 3,
                    "conditions": [{"type": "Failed", "reason": "BackoffLimitExceeded"}],
                },
            }
        ]
    },
    "/apis/batch/v1/namespaces/ns/cronjobs": {
        "items": [
            {
                "metadata": {"name": "nightly", "uid": "uid-cron"},
                "spec": {"suspend": True},
                "status": {"lastScheduleTime": "2026-02-01T00:00:00Z", "active": []},
            }
        ]
    },
    "/apis/apps/v1/namespaces/ns/deployments": {
        "items": [
            {
                "metadata": {"name": "web", "uid": "uid-web"},
                "spec": {"replicas": 1},
                "status": {
                    "readyReplicas": 1,
                    "availableReplicas": 1,
                    "conditions": [{"type": "Available", "status": "True"}],
                },
            }
        ]
    },
    "/api/v1/namespaces/ns/events": {"items": []},
    "/api/v1/namespaces/ns/endpoints": {"items": []},
    "/api/v1/namespaces/ns/persistentvolumeclaims": {"items": []},
    "/api/v1/namespaces/ns/resourcequotas": {"items": []},
    "/api/v1/nodes": {"items": []},
}


def _bare(path: str) -> str:
    """The path without its page query: the fake serves one page of everything."""
    return path.split("?")[0]


async def _fetch(path):
    if _bare(path) not in FIXTURE:
        raise RuntimeError("403 forbidden")
    return FIXTURE[_bare(path)]


async def test_every_source_the_scanner_needs_is_fetched():
    snap = await triage_snapshot(_fetch, "ns")
    assert snap.services and snap.ingresses and snap.hpas and snap.pdbs
    assert snap.jobs and snap.cronjobs and snap.replicasets and snap.deployments
    assert snap.errors == [], snap.errors


async def test_a_pod_carries_its_uid_and_owner():
    snap = await triage_snapshot(_fetch, "ns")
    pod = snap.pods[0]
    assert pod["uid"] == "uid-web-6f9c-abc"
    assert pod["owner"]["kind"] == "ReplicaSet" and pod["owner"]["name"] == "web-6f9c"


async def test_the_owner_of_a_pod_resolves_through_its_replicaset_to_the_deployment():
    snap = await triage_snapshot(_fetch, "ns")
    owner = snap.owner_of(snap.pods[0])
    assert (owner["kind"], owner["name"]) == ("Deployment", "web")


def test_an_owner_of_another_kind_is_returned_as_it_is():
    snap = Snapshot(namespace="ns")
    owner = snap.owner_of({"owner": {"kind": "StatefulSet", "name": "db"}})
    assert owner == {"kind": "StatefulSet", "name": "db"}


def test_a_pod_with_no_owner_groups_to_nothing():
    assert Snapshot(namespace="ns").owner_of({}) is None


def test_an_unresolvable_replicaset_falls_back_to_it():
    snap = Snapshot(namespace="ns")
    owner = snap.owner_of({"owner": {"kind": "ReplicaSet", "name": "gone-1"}})
    assert owner["kind"] == "ReplicaSet"


async def test_a_forbidden_kind_is_recorded_and_the_rest_of_the_snapshot_stands():
    async def fetch(path):
        if _bare(path).endswith("/poddisruptionbudgets"):
            raise RuntimeError("403 forbidden")
        return FIXTURE.get(_bare(path), {"items": []})

    snap = await triage_snapshot(fetch, "ns")
    assert any("pdbs" in e for e in snap.errors)
    assert snap.services and snap.deployments, "a hidden kind must not blind the scan"


async def test_an_ingress_reports_its_backend_and_its_address():
    snap = await triage_snapshot(_fetch, "ns")
    ingress = snap.ingresses[0]
    assert ingress["backends"] == [{"name": "web", "port": 8080, "port_name": None}]
    assert ingress["addresses"] == ["10.0.0.9"]


def test_an_hpa_condition_and_a_job_failure_survive_the_summary():
    import asyncio

    snap = asyncio.run(triage_snapshot(_fetch, "ns"))
    assert snap.hpas[0]["conditions"][0]["reason"] == "FailedGetResourceMetric"
    assert snap.jobs[0]["failed"] == 3
    assert snap.jobs[0]["conditions"][0]["reason"] == "BackoffLimitExceeded"
    assert snap.pdbs[0]["allowed"] == 0
    assert snap.cronjobs[0]["suspended"] is True
