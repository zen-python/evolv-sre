"""The path a fix reads must be one the broker accepts, or none at all.

The 8x1 run died at scenario 31 because a Job built
`/apis/apps/v1/namespaces/ns/None/migrate`: no plural, the wrong API group, and a 403
that took the rest of the session with it.
"""

import pytest

from evolv.graph.nodes.propose import UnsupportedKind, live_path
from evolv.refs import ObjRef


def test_a_job_is_in_the_batch_group():
    assert live_path(ObjRef(kind="Job", name="migrate", namespace="ns")) == (
        "/apis/batch/v1/namespaces/ns/jobs/migrate"
    )


def test_a_cronjob_is_in_the_batch_group():
    assert live_path(ObjRef(kind="CronJob", name="nightly", namespace="ns")) == (
        "/apis/batch/v1/namespaces/ns/cronjobs/nightly"
    )


def test_the_known_kinds_keep_their_groups():
    assert live_path(ObjRef(kind="Deployment", name="hog", namespace="ns")).startswith(
        "/apis/apps/v1/"
    )
    assert live_path(ObjRef(kind="Ingress", name="web", namespace="ns")).startswith(
        "/apis/networking.k8s.io/v1/"
    )
    assert live_path(ObjRef(kind="Service", name="web", namespace="ns")).startswith("/api/v1/")


def test_a_kind_with_no_path_is_refused_rather_than_mangled():
    """The bug was a path with `None` in it, not an exception."""
    with pytest.raises(UnsupportedKind, match="Widget"):
        live_path(ObjRef(kind="Widget", name="w", namespace="ns"))


def test_every_path_it_builds_has_no_none_and_no_empty_segment():
    kinds = [
        "Deployment",
        "StatefulSet",
        "DaemonSet",
        "Pod",
        "Service",
        "Ingress",
        "NetworkPolicy",
        "ResourceQuota",
        "LimitRange",
        "HorizontalPodAutoscaler",
        "PersistentVolumeClaim",
        "Job",
        "CronJob",
    ]
    for kind in kinds:
        path = live_path(ObjRef(kind=kind, name="x", namespace="ns"))
        assert "None" not in path, (kind, path)
        assert "//" not in path, (kind, path)
        assert path.endswith("/x"), (kind, path)
