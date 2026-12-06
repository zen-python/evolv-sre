"""LLM access behind langchain-core. Imported on first call, never at startup."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from evolv.config import settings


class EgressDenied(RuntimeError):
    pass


@lru_cache(maxsize=1)
def chat_model() -> Any:
    """A chat model with retries. Provider package imported lazily."""
    from langchain_openai import ChatOpenAI

    s = settings()
    key = os.environ.get(s.api_key_env)
    if not key and not (s.base_url and _is_local(s.base_url)):
        raise EgressDenied(
            f"no model credential: set {s.api_key_env} (or point EVOLV_BASE_URL at a local "
            "OpenAI-compatible server)"
        )
    return ChatOpenAI(
        model=s.model,
        base_url=s.base_url,
        api_key=key or "not-needed-for-local",
        temperature=s.temperature,
        max_retries=4,
        timeout=120,
        # A live run injects a recording transport here, so the prompt log is written
        # from the bytes actually sent rather than from what the agent believes it sent.
        http_async_client=_http_client(),
    )


_HTTP_CLIENT: Any = None


def set_http_client(client: Any) -> None:
    """Install the client every model call uses; None restores the default."""
    global _HTTP_CLIENT
    _HTTP_CLIENT = client
    chat_model.cache_clear()


def _http_client() -> Any:
    return _HTTP_CLIENT


def check_egress(llm_egress: str) -> None:
    """local_only clusters may only talk to a local OpenAI-compatible endpoint."""
    s = settings()
    if llm_egress == "local_only" and not (s.base_url and _is_local(s.base_url)):
        raise EgressDenied(
            "policy is llm_egress=local_only but no local endpoint is configured "
            "(set EVOLV_BASE_URL to a local OpenAI-compatible server)"
        )


def _is_local(url: str) -> bool:
    from urllib.parse import urlparse

    host = urlparse(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


def token_count(messages: Any) -> int:
    """Cheap estimate for budgeting: characters over four."""
    total = 0
    for m in messages:
        content = getattr(m, "content", m)
        total += len(str(content))
    return total // 4
