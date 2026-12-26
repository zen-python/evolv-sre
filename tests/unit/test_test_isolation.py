"""A unit test must never read the operator's kubeconfig or dial a non-local host."""

from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest


def test_the_kubeconfig_is_empty_and_isolated(monkeypatch):
    cfg = os.environ.get("KUBECONFIG")
    assert cfg, "KUBECONFIG must point at an empty temp file for non-live tests"
    assert Path(cfg).read_text() == "", "the test kubeconfig must be empty"
    from evolv.cluster import kubeconfig_path

    assert kubeconfig_path() == Path(cfg), "the real home kubeconfig must not be consulted"


def test_kubernetes_and_proxy_variables_are_cleared():
    for key in os.environ:
        assert not key.startswith("KUBERNETES_"), key
        assert key.lower() not in {"http_proxy", "https_proxy", "all_proxy"}, key


def test_a_socket_to_a_non_local_host_is_blocked():
    with pytest.raises(AssertionError, match="non-loopback socket blocked"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)


@pytest.mark.live
def test_the_live_marker_exempts_a_test(request):
    """A test explicitly marked `live` opts out of the isolation fixture."""
    assert getattr(request.node, "_isolation_exempt", False)
