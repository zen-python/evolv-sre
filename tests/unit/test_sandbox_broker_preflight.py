"""Preflight must exercise one harmless GET through the broker from inside a sandbox."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from evolv.eval.preflight import check_sandbox_broker


def result(exit_code=0, stdout="", stderr=""):
    return SimpleNamespace(exit_code=exit_code, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize(
    "res, want",
    [
        (result(0, '{"major": "1", "gitVersion": "v1.37.0"}'), "ok"),
        (result(1, stderr="token unavailable: Client error '403 Forbidden'"), "token"),
        (result(1, stderr="403:bad capability token"), "capability token"),
        (result(1, stderr="CERTIFICATE_VERIFY_FAILED"), "TLS"),
        (result(1, stderr="K8S_BROKER is not set; the sandbox has no broker"), "socket"),
        (result(1, stderr="Connection refused"), "broker down"),
    ],
    ids=["ok", "token", "capability", "tls", "socket", "down"],
)
def test_each_sandbox_to_broker_outcome_is_named(res, want):
    called = []

    def fake_call(spec):
        called.append(spec)
        return res

    check = check_sandbox_broker("agent-lab", call=fake_call)
    assert called and "/version" in called[0].script
    assert called[0].tool == "preflight"
    if want == "ok":
        assert check.ok and "/version" in check.detail
    else:
        assert not check.ok and want.lower() in check.detail.lower()


def test_a_missing_sandbox_runtime_is_named_not_hung():
    def no_runtime(spec):
        return result(1, stderr="no bwrap or container runtime available")

    check = check_sandbox_broker("agent-lab", call=no_runtime)
    assert not check.ok and "sandbox" in check.detail.lower()
