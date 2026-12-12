"""Is the model endpoint reachable, before anything is staged against a cluster?

Smoke A applied a namespace, then died on `ConnectError` at the first model call: the
cluster work was wasted and the failure arrived as a traceback from inside the graph.
This asks the question first, from outside, and answers it in one line.

It never sends a credential: the request carries no Authorization header, and any status
counts as reachable — a 401 is a working endpoint refusing an anonymous request, which is
exactly what a reachability check should see. It costs nothing because it asks for the
model list, not for a completion.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
DEFAULT_BASE = "https://api.openai.com/v1"


@dataclass
class Endpoint:
    """Where the model lives, said in a way that cannot leak a credential."""

    host: str
    port: int
    scheme: str
    proxy: str  # "set" or "unset"

    def describe(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port} (proxy {self.proxy})"


@dataclass
class Probe:
    endpoint: Endpoint
    reachable: bool
    detail: str
    status: int | None = None

    def line(self) -> str:
        mark = "ok  " if self.reachable else "FAIL"
        return f"[{mark}] llm endpoint {self.endpoint.describe()}: {self.detail}"


def endpoint_of(base_url: str | None, env: dict[str, str] | None = None) -> Endpoint:
    """The host and port to check. The URL's path is kept out of every message."""
    url = base_url or DEFAULT_BASE
    parsed = urlparse(url)
    scheme = parsed.scheme or "https"
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    source = env if env is not None else __import__("os").environ
    proxy = "set" if any(source.get(name) for name in PROXY_VARS) else "unset"
    return Endpoint(host=host, port=port, scheme=scheme, proxy=proxy)


def models_url(base_url: str | None) -> str:
    """`{base}/models`, rebuilt from the parsed parts.

    A URL can carry `user:password@`, and httpx turns that into an `Authorization`
    header. Rebuilding drops the userinfo, so the probe cannot send a credential even
    when the configured endpoint contains one.
    """
    parsed = urlparse(base_url or DEFAULT_BASE)
    scheme = parsed.scheme or "https"
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    return f"{scheme}://{host}{port}{parsed.path.rstrip('/')}/models"


def _resolve(host: str, port: int, timeout: float) -> tuple[bool, str]:
    """DNS, then TCP. Reported apart, because the two failures need different fixes."""
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return False, f"dns: {host} does not resolve ({exc.__class__.__name__})"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError as exc:
        return False, f"tcp: {host}:{port} refused or timed out ({exc.__class__.__name__})"
    return True, ""


def probe(
    base_url: str | None,
    *,
    timeout: float = 5.0,
    env: dict[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Probe:
    """Reach the endpoint: DNS, TCP, then an anonymous GET of `{base}/models`."""
    endpoint = endpoint_of(base_url, env)
    if not endpoint.host:
        return Probe(endpoint, False, "no host in the endpoint URL")
    models = models_url(base_url)
    try:
        with httpx.Client(timeout=timeout, transport=transport, follow_redirects=False) as client:
            response = client.get(models, headers={"accept": "application/json"})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.HTTPError) as exc:
        ok, why = _resolve(endpoint.host, endpoint.port, timeout)
        if ok:
            why = f"tcp: {endpoint.host}:{endpoint.port} answered but the request failed"
        return Probe(endpoint, False, f"{why} ({exc.__class__.__name__})")
    # Any status is a reachable endpoint: 401 means it is up and asking for a key.
    return Probe(
        endpoint, True, f"answered HTTP {response.status_code}", status=response.status_code
    )
