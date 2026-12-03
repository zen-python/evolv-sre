"""Runtime credentials from TokenRequest. The broker holds the only copy."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class Token:
    value: str
    expires_at: float
    lifetime: float = 3600.0

    def ttl(self) -> float:
        return max(0.0, self.expires_at - time.time())

    def needs_refresh(self) -> bool:
        """Refresh at 80% of TTL so a request never races expiry."""
        return self.ttl() <= 0 or time.time() >= self.expires_at - 0.2 * self.lifetime


class TokenUnavailable(Exception):
    pass


class TokenSource:
    """Mints short-lived tokens for the agent ServiceAccount via TokenRequest.

    Uses the bootstrap/admin client only to mint; never writes a token to disk.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        server: str,
        namespace: str,
        sa: str,
        expiration_s: int = 3600,
        verify: Any = True,
    ) -> None:
        self._client = client
        self._verify = verify
        self._server = server.rstrip("/")
        self._namespace = namespace
        self._sa = sa
        self._expiration = expiration_s
        self._token: Token | None = None

    async def get(self) -> str:
        if self._token is None or self._token.needs_refresh():
            await self.refresh()
        assert self._token is not None
        return self._token.value

    async def refresh(self) -> None:
        url = f"{self._server}/api/v1/namespaces/{self._namespace}/serviceaccounts/{self._sa}/token"
        body = {
            "apiVersion": "authentication.k8s.io/v1",
            "kind": "TokenRequest",
            "spec": {"expirationSeconds": self._expiration},
        }
        try:
            client = self._client
            if self._verify is not True:
                # The shared client was built for a different endpoint's trust store.
                client = httpx.AsyncClient(verify=self._verify, timeout=20.0)
            try:
                resp = await client.post(url, json=body)
                resp.raise_for_status()
            finally:
                if client is not self._client:
                    await client.aclose()
        except httpx.HTTPError as exc:
            raise TokenUnavailable(str(exc)) from exc
        data = resp.json()
        status = data.get("status") or {}
        value = status.get("token")
        if not value:
            raise TokenUnavailable("TokenRequest returned no token")
        expires = status.get("expirationTimestamp")
        self._token = Token(value, _parse_ts(expires), float(self._expiration))

    def invalidate(self) -> None:
        self._token = None


def _parse_ts(value: str | None) -> float:
    if not value:
        return time.time() + 3600
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
