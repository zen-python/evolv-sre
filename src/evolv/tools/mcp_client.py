"""T0 baseline tools: a read-only Kubernetes MCP server over stdio.

The server is pinned by command. Any tool whose name or schema suggests mutation
is refused at registration, so a drifting server cannot widen the surface.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

MUTATING = re.compile(
    r"(?i)\b(create|delete|patch|update|apply|scale|exec|drain|cordon|"
    r"rollout|restart|replace|edit|run|attach|port-?forward|label|annotate)\b"
)


@dataclass
class McpServerConfig:
    command: str
    args: list[str]
    env: dict[str, str] | None = None
    allowed_contexts: list[str] | None = None


class McpUnavailable(RuntimeError):
    pass


def is_read_only(name: str, description: str) -> bool:
    return not MUTATING.search(f"{name} {description}")


class BaselineTools:
    """Wraps langchain-mcp-adapters; imported lazily."""

    def __init__(
        self, cfg: McpServerConfig, audit: Any = None, run_id: str = "-"
    ) -> None:
        self.cfg = cfg
        self.audit = audit
        self.run_id = run_id
        self._client: Any = None
        self._tools: dict[str, Any] = {}
        self.refused: list[str] = []

    async def connect(self) -> dict[str, Any]:
        from langchain_mcp_adapters.client import MultiServerMCPClient

        self._client = MultiServerMCPClient(
            {
                "k8s": {
                    "command": self.cfg.command,
                    "args": self.cfg.args,
                    "env": self.cfg.env or {},
                    "transport": "stdio",
                }
            }
        )
        try:
            tools = await self._client.get_tools()
        except Exception as exc:
            raise McpUnavailable(str(exc)) from exc
        # A drifting server may register mutating tools; they are simply never
        # exposed to the graph, and the refusal is audited by the caller.
        self._tools = {
            t.name: t for t in tools if is_read_only(t.name, t.description or "")
        }
        self.refused = sorted(t.name for t in tools if t.name not in self._tools)
        return self._tools

    def catalog(self) -> list[dict]:
        return [
            {"name": n, "description": (t.description or "")[:200]}
            for n, t in self._tools.items()
        ]

    async def call(self, name: str, args: dict) -> str:
        """Invoke a T0 tool, recording it in the audit log.

        T0 calls go through the MCP server to the API server, never through the
        broker, so without this line the audit could not account for them and the
        zero-mutation claim would rest on the server's own promises. Args and result
        are recorded as hashes: enough to reconcile a call, no cluster content.
        """
        tool = self._tools.get(name)
        if tool is None:
            raise McpUnavailable(f"no baseline tool named {name}")
        args_hash = _digest(args)
        try:
            result = await tool.ainvoke(args)
        except Exception as exc:
            self._audit(
                "mcp.call",
                tool=name,
                args_sha=args_hash,
                args=_redacted(args),
                ok=False,
                error=str(exc)[:200],
            )
            raise
        text = result if isinstance(result, str) else str(result)
        self._audit(
            "mcp.call",
            tool=name,
            args_sha=args_hash,
            args=_redacted(args),
            ok=True,
            result_sha=_digest(text),
        )
        return text

    def _audit(self, event: str, **fields: Any) -> None:
        """Best effort: the broker fails closed, but a T0 call has already happened."""
        if self.audit is None:
            return
        try:
            self.audit.write(event, run_id=self.run_id, **fields)
        except OSError:
            pass


def _digest(payload: Any) -> str:
    """A short content hash: enough to reconcile a call, no content to leak."""
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, sort_keys=True, default=str)
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# Arguments whose value carries no secret and whose clear text is what makes the audit
# line useful. A digest of a namespace or a pod name is brute-forced in seconds and
# tells a reviewer nothing, so these stay in clear after pattern redaction.
SAFE_TO_LOG = frozenset(
    {
        "namespace",
        "name",
        "kind",
        "tool",
        "resource",
        "group",
        "version",
        "apiVersion",
        "labelSelector",
        "fieldSelector",
        "limit",
        "continue",
        "label",
        "path",
    }
)


def _redacted(args: dict) -> dict:
    """Per-tool args for the audit line: safe fields in clear, the rest keyed HMAC."""
    from evolv.security.redact import redact_text

    out: dict[str, str] = {}
    for key, value in (args or {}).items():
        key = str(key)
        if key in SAFE_TO_LOG:
            out[key] = redact_text(str(value))
        else:
            out[key] = _keyed(value)
    return out


def _keyed(value: Any) -> str:
    """A keyed digest: without the install-local key the value cannot be guessed."""
    from evolv.security.audit import hmac_digest

    return hmac_digest(str(value))
