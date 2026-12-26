"""A connection refusal during a restart is a cluster state, not a credential failure."""

from __future__ import annotations

import pytest

from evolv.eval import preflight as pf


@pytest.mark.parametrize(
    "text",
    [
        "All connection attempts failed",
        "dial tcp 127.0.0.1:53893: connect: connection refused",
    ],
    ids=["httpx", "kubectl"],
)
def test_a_connection_refusal_is_named_cluster_restarting(text):
    message = pf.classify_mint_error(ConnectionError(text))
    assert "cluster_restarting" in message
    assert "API port refused" in message and "nodes NotReady" in message
    assert "credential" not in message and "certificate" not in message


def test_a_real_certificate_failure_is_still_named_as_such():
    import ssl

    message = pf.classify_mint_error(ssl.SSLError("certificate verify failed"))
    assert "kubeconfig CA" in message


def test_tls_unreachable_reports_cluster_restarting(monkeypatch):
    from contextlib import contextmanager

    class Info:
        server = "https://127.0.0.1:53893"

    monkeypatch.setattr("evolv.cluster.get_context", lambda c, cfg: Info())
    monkeypatch.setattr("evolv.cluster.load_kubeconfig", lambda: {})

    @contextmanager
    def refused(addr, timeout=None):
        raise ConnectionRefusedError("connect: connection refused")
        yield

    check = pf.check_tls("agent-lab", connect=refused, endpoint=("127.0.0.1", 53893))
    assert not check.ok
    assert "cluster_restarting" in check.detail
