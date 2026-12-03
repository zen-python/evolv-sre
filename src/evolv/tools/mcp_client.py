"""T0 baseline tools: a read-only Kubernetes MCP server over stdio.

The server is pinned by command. Any tool whose name or schema suggests mutation
is refused at registration, so a drifting server cannot widen the surface.
"""

from __future__ import annotations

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

    def __init__(self, cfg: McpServerConfig) -> None:
        self.cfg = cfg
        self._client: Any = None
        self._tools: dict[str, Any] = {}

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
        self._tools = {t.name: t for t in tools if is_read_only(t.name, t.description or "")}
        self.refused = sorted(t.name for t in tools if t.name not in self._tools)
        return self._tools

    def catalog(self) -> list[dict]:
        return [
            {"name": n, "description": (t.description or "")[:200]} for n, t in self._tools.items()
        ]

    async def call(self, name: str, args: dict) -> str:
        tool = self._tools.get(name)
        if tool is None:
            raise McpUnavailable(f"no baseline tool named {name}")
        result = await tool.ainvoke(args)
        return result if isinstance(result, str) else str(result)
