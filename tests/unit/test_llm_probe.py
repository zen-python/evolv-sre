"""The endpoint is checked before anything is staged, and the check leaks nothing."""

import httpx

from evolv.eval.llm_probe import endpoint_of, probe


def _transport(status: int) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in {k.lower() for k in request.headers}, "the key is never sent"
        return httpx.Response(status, json={})

    return httpx.MockTransport(handler)


def test_a_401_is_a_reachable_endpoint():
    """A working endpoint refusing an anonymous request is exactly what we want to see."""
    result = probe("https://api.example.test/v1", transport=_transport(401), env={})
    assert result.reachable and result.status == 401
    assert "answered HTTP 401" in result.detail


def test_a_500_still_proves_the_endpoint_is_there():
    assert probe("https://api.example.test/v1", transport=_transport(500), env={}).reachable


def test_the_request_goes_to_the_models_path_and_carries_no_key():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    probe("https://api.example.test/v1", transport=httpx.MockTransport(handler), env={})
    assert seen == ["https://api.example.test/v1/models"]


def test_a_connection_error_is_unreachable_and_named():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    result = probe("http://127.0.0.1:9/v1", transport=httpx.MockTransport(handler), env={})
    assert not result.reachable
    assert result.detail.startswith(("tcp:", "dns:")), result.detail


def test_a_timeout_is_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    result = probe("http://127.0.0.1:9/v1", transport=httpx.MockTransport(handler), env={})
    assert not result.reachable and "ReadTimeout" in result.detail


def test_the_endpoint_is_shown_as_host_and_port_only():
    endpoint = endpoint_of("https://user:secret@api.example.test:8443/v1", env={})
    assert endpoint.host == "api.example.test" and endpoint.port == 8443
    assert "secret" not in endpoint.describe() and "user" not in endpoint.describe()
    assert "/v1" not in endpoint.describe()


def test_the_proxy_is_reported_as_set_or_unset_by_name_only():
    assert endpoint_of("https://api.example.test/v1", env={}).proxy == "unset"
    assert (
        endpoint_of("https://api.example.test/v1", env={"HTTPS_PROXY": "http://p:8080"}).proxy
        == "set"
    )
    assert (
        endpoint_of("https://api.example.test/v1", env={"https_proxy": "http://p:8080"}).proxy
        == "set"
    )


def test_the_line_never_carries_the_key_or_the_full_url():
    line = probe(
        "https://user:secret@api.example.test/v1", transport=_transport(200), env={}
    ).line()
    assert "secret" not in line and "user" not in line


def test_an_unset_base_url_probes_the_default_the_agent_would_use():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    assert probe(None, transport=httpx.MockTransport(handler), env={}).reachable
    assert seen == ["https://api.openai.com/v1/models"], "the endpoint the run would use"


def test_a_url_with_no_host_is_unreachable_rather_than_a_crash():
    assert not probe(
        "://nohost", transport=httpx.MockTransport(lambda r: httpx.Response(200)), env={}
    ).reachable


def test_the_cli_refuses_before_staging_when_the_endpoint_is_down(monkeypatch):
    """Smoke A staged a namespace and then died at the first call."""
    from typer.testing import CliRunner

    import evolv.cli as cli
    import evolv.eval.llm_probe as probe_mod

    applied: list[str] = []
    monkeypatch.setattr(
        probe_mod,
        "probe",
        lambda url, **kw: probe_mod.Probe(
            probe_mod.Endpoint("api.example.test", 443, "https", "unset"),
            False,
            "dns: api.example.test does not resolve (gaierror)",
        ),
    )
    monkeypatch.setattr(cli, "probe_llm", probe_mod.probe, raising=False)
    import evolv.eval.session as session_mod

    monkeypatch.setattr(session_mod, "run_session", lambda **kw: applied.append("staged") or None)

    result = CliRunner().invoke(cli.app, ["live", "--scenario", "02", "--yes"])
    assert result.exit_code != 0
    assert "not reachable" in result.output
    assert applied == [], "nothing may be staged when the endpoint is down"


def test_preflight_prints_the_endpoint_and_never_the_key(monkeypatch):
    from typer.testing import CliRunner

    import evolv.cli as cli
    import evolv.eval.llm_probe as probe_mod

    monkeypatch.setattr(
        probe_mod,
        "probe",
        lambda url, **kw: probe_mod.Probe(
            probe_mod.Endpoint("api.example.test", 443, "https", "set"),
            True,
            "answered HTTP 401",
            401,
        ),
    )
    monkeypatch.setattr(cli, "probe_llm", probe_mod.probe, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "x" * 30)

    result = CliRunner().invoke(cli.app, ["live", "--preflight"])
    assert "api.example.test:443" in result.output
    assert "proxy set" in result.output
    assert "sk-" not in result.output
