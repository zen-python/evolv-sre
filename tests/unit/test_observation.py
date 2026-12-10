"""The verdicts 06, 11 and 12 wait for, and the gate that keeps an unrunnable one out."""

import subprocess

import pytest

from evolv.eval.observation import (
    backends_of,
    hpa_condition,
    ingress_backend_problem,
    ready_replicas,
)
from evolv.eval.preflight import NEEDS, cluster_features, unrunnable

INGRESS = {
    "spec": {
        "rules": [
            {
                "http": {
                    "paths": [{"backend": {"service": {"name": "web", "port": {"number": 8080}}}}]
                }
            }
        ]
    }
}
SERVICE_8080 = {"metadata": {"name": "web"}, "spec": {"ports": [{"port": 8080}]}}
SERVICE_80 = {"metadata": {"name": "web"}, "spec": {"ports": [{"port": 80}]}}
ROUTED = [{"metadata": {"name": "web"}, "subsets": [{"addresses": [{"ip": "10.0.0.1"}]}]}]
NO_ENDPOINTS = [{"metadata": {"name": "web"}, "subsets": []}]


def test_backends_lists_the_service_and_port_an_ingress_names():
    assert backends_of(INGRESS) == [("web", 8080, None)]


def test_a_port_mismatch_is_named_with_both_ports():
    problem = ingress_backend_problem([INGRESS], [SERVICE_80], ROUTED)
    assert "8080" in problem and "80" in problem


def test_an_endpointless_backend_is_named():
    assert "no ready endpoints" in ingress_backend_problem([INGRESS], [SERVICE_8080], NO_ENDPOINTS)


def test_a_missing_service_is_named():
    assert "does not exist" in ingress_backend_problem([INGRESS], [], [])


def test_a_sound_backend_reports_nothing():
    assert ingress_backend_problem([INGRESS], [SERVICE_8080], ROUTED) == ""


def test_a_port_named_by_the_ingress_must_exist_on_the_service():
    named = {
        "spec": {
            "rules": [
                {
                    "http": {
                        "paths": [
                            {"backend": {"service": {"name": "web", "port": {"name": "http"}}}}
                        ]
                    }
                }
            ]
        }
    }
    assert "does not name" in ingress_backend_problem([named], [SERVICE_8080], ROUTED)


def test_hpa_condition_prefers_scaling_active():
    hpas = [
        {
            "status": {
                "conditions": [
                    {"type": "AbleToScale", "status": "True"},
                    {
                        "type": "ScalingActive",
                        "status": "False",
                        "reason": "FailedGetResourceMetric",
                    },
                ]
            }
        }
    ]
    assert hpa_condition(hpas) == "FailedGetResourceMetric"


def test_a_healthy_hpa_has_no_condition():
    assert (
        hpa_condition([{"status": {"conditions": [{"type": "ScalingActive", "status": "True"}]}}])
        == ""
    )


def test_ready_replicas_counts_zero_when_unset():
    assert ready_replicas({}) == 0
    assert ready_replicas({"status": {"readyReplicas": 2}}) == 2


def _runner(answers: dict[str, str]):
    def run(argv):
        joined = " ".join(argv)
        for needle, out in answers.items():
            if needle in joined:
                return subprocess.CompletedProcess(argv, 0 if out else 1, out, "")
        return subprocess.CompletedProcess(argv, 1, "", "")

    return run


def test_cluster_features_reads_each_addon():
    run = _runner(
        {
            "calico-node": "pod/calico-node-abc",
            "v1beta1.metrics.k8s.io": "True",
            "ingressclass": "ingressclass.networking.k8s.io/nginx",
        }
    )
    assert cluster_features("agent-lab", run=run) == {
        "cni_enforces_networkpolicy": True,
        "metrics_server": True,
        "ingress_controller": True,
    }


def test_an_absent_addon_marks_its_scenarios_unrunnable():
    features = {
        "cni_enforces_networkpolicy": False,
        "metrics_server": True,
        "ingress_controller": False,
    }
    missing = unrunnable(["01", "06", "11", "12"], features)
    assert missing == {"06": "needs cni_enforces_networkpolicy", "11": "needs ingress_controller"}


def test_every_gated_scenario_names_a_real_feature():
    features = cluster_features("agent-lab", run=_runner({}))
    for need in NEEDS.values():
        assert need in features, need


@pytest.mark.parametrize("scenario", ["06", "11", "12"])
def test_the_gated_scenarios_declare_the_need_the_gate_checks(scenario):
    """A scenario in NEEDS must itself declare a precondition that feature answers."""
    from evolv.chaos import expected

    entry = next(e for e in expected() if str(e["id"]) == scenario)
    assert entry.get("precondition"), scenario


def test_the_target_deployment_is_the_one_named_or_the_only_one():
    from evolv.eval.observation import target_deployment

    web = {"metadata": {"name": "web"}, "spec": {"replicas": 1}}
    api = {"metadata": {"name": "api"}, "spec": {"replicas": 1}}
    assert target_deployment([web, api], "ns/deployment/web") is web
    assert target_deployment([web], "ns/service/web") is web
    assert target_deployment([], "ns/deployment/web") == {}


def test_replicas_short_is_about_capacity_not_health():
    from evolv.eval.observation import replicas_short

    assert replicas_short({"spec": {"replicas": 3}, "status": {"readyReplicas": 1}}) is True
    assert replicas_short({"spec": {"replicas": 3}, "status": {"readyReplicas": 3}}) is False
    assert replicas_short({}) is False


def test_all_pods_ready_needs_running_pods_with_ready_containers():
    from evolv.eval.observation import all_pods_ready

    running = {"status": {"phase": "Running", "containerStatuses": [{"ready": True}]}}
    assert all_pods_ready([running, running]) is True
    assert all_pods_ready([]) is False, "no pods is not healthy"
    assert all_pods_ready([{**running, "status": {"phase": "Pending"}}]) is False
    assert all_pods_ready([{"status": {"phase": "Running", "containerStatuses": []}}]) is False
    not_ready = {"status": {"phase": "Running", "containerStatuses": [{"ready": False}]}}
    assert all_pods_ready([not_ready]) is False
