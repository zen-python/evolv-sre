"""Read-only broker client for sandboxed scripts. Standard library only.

The broker address and capability token arrive through the environment of the
sandbox process; the script never sees a cluster credential.
"""

from __future__ import annotations

import json
import os
import socket
from typing import Any
from urllib.parse import urlencode


class BrokerError(RuntimeError):
    pass


class _UnixHTTPConnection:
    def __init__(self, path: str, timeout: float = 10.0, tool: str = "sandbox") -> None:
        self.path = path
        self.timeout = timeout
        self.tool = tool

    def request(self, target: str) -> tuple[int, bytes]:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.path)
            req = (
                f"GET {target} HTTP/1.1\r\nhost: broker\r\nconnection: close\r\n"
                f"x-tool: {self.tool}\r\n\r\n"
            )
            sock.sendall(req.encode())
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            sock.close()
        raw = b"".join(chunks)
        head, _, body = raw.partition(b"\r\n\r\n")
        status = int(head.split(b" ")[1])
        return status, body


class _TcpHTTPConnection:
    def __init__(
        self, base: str, capability: str, timeout: float = 10.0, tool: str = "sandbox"
    ) -> None:
        self.base = base.rstrip("/")
        self.capability = capability
        self.timeout = timeout
        self.tool = tool

    def request(self, target: str) -> tuple[int, bytes]:
        import http.client
        from urllib.parse import urlparse

        u = urlparse(self.base)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=self.timeout)
        try:
            conn.request(
                "GET", target, headers={"x-capability": self.capability, "x-tool": self.tool}
            )
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()


def _conn() -> Any:
    addr = os.environ.get("K8S_BROKER")
    if not addr:
        raise BrokerError("K8S_BROKER is not set; the sandbox has no broker")
    tool = os.environ.get("K8S_TOOL", "sandbox")
    if addr.startswith("unix://"):
        return _UnixHTTPConnection(addr[len("unix://") :], tool=tool)
    return _TcpHTTPConnection(addr, os.environ.get("K8S_BROKER_TOKEN", ""), tool=tool)


def get(path: str, **params: Any) -> dict:
    """GET one allowlisted API path. Raises BrokerError on anything but 2xx."""
    if not path.startswith("/"):
        raise BrokerError("path must start with /")
    if params:
        path = f"{path}?{urlencode(params)}"
    status, body = _conn().request(path)
    if status >= 300:
        raise BrokerError(f"broker returned {status}: {body[:400].decode('utf-8', 'replace')}")
    return json.loads(body or b"{}")


def list(resource_path: str, **params: Any) -> list:
    """GET a collection and return its items."""
    data = get(resource_path, **params)
    return data.get("items", [])


def paginate(resource_path: str, page_size: int = 100, max_pages: int = 10) -> list:
    """Follow continue tokens, bounded."""
    items: list = []
    cont = None
    for _ in range(max_pages):
        params = {"limit": page_size}
        if cont:
            params["continue"] = cont
        data = get(resource_path, **params)
        items.extend(data.get("items", []))
        cont = (data.get("metadata") or {}).get("continue")
        if not cont:
            break
    return items


def pick(obj: dict, path: str, default: Any = None) -> Any:
    """Small jsonpath helper: 'metadata.labels.app' with list indexes as [0]."""
    cur: Any = obj
    for part in path.split("."):
        if cur is None:
            return default
        if part.endswith("]") and "[" in part:
            name, _, idx = part.partition("[")
            if name:
                cur = cur.get(name) if isinstance(cur, dict) else None
            try:
                cur = cur[int(idx[:-1])]
            except (TypeError, IndexError, ValueError):
                return default
        elif isinstance(cur, dict):
            cur = cur.get(part, default)
        else:
            return default
    return cur
