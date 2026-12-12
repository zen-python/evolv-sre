"""A prompt log written from the bytes sent, not from what the agent believes it sent.

The canary scan is only worth anything if the log sees every request. An agent-written
log has the same blind spot the meter had: a path that skips the logging is invisible.
This is an httpx transport, so it sits under every request the model client makes, and
it records the request body as it was sent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx


class PromptLog:
    """Every request body a model client sends, in order, as JSON lines."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.prompts: list[str] = []

    def record(self, body: bytes) -> None:
        """Append one request body, in a file only its owner can read.

        This is written from an HTTP transport, where a plain `open()` inherits the umask
        and left the most cluster-dense artifact in the run world-readable (0644) while
        every other artifact was 0600.
        """
        text = body.decode("utf-8", "replace")
        self.prompts.append(text)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(json.dumps({"body": text}) + "\n")
        os.chmod(self.path, 0o600)

    def read(self) -> list[str]:
        if not self.path.exists():
            return []
        return [json.loads(line)["body"] for line in self.path.read_text().splitlines() if line]


class RecordingTransport(httpx.AsyncBaseTransport):
    """Passes every request to `inner`, recording its body and charging the meter.

    A retry is a separate request that costs input tokens again, so the cap is checked
    here, once per request, rather than once per logical call: a call that retries four
    times is four requests and must be bounded and counted as four.
    """

    def __init__(
        self, inner: httpx.AsyncBaseTransport | None, log: PromptLog, meter: Any = None
    ) -> None:
        self.inner = inner or httpx.AsyncHTTPTransport()
        self.log = log
        self.meter = meter

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        if self.meter is not None:
            self.meter.note_request()
            check = getattr(self.meter, "check_before_call", None)
            if check is not None:
                # The body is the whole request. Four characters per token, scaled by the
                # same safety factor the runtime uses, so the two estimates agree.
                from evolv.config import settings

                check(int(len(body) / 4 * settings().token_safety_factor))
        self.log.record(body)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


def client_for(log: PromptLog, inner: Any = None, meter: Any = None) -> httpx.AsyncClient:
    """An httpx client whose every request is logged and charged, for a model client."""
    return httpx.AsyncClient(transport=RecordingTransport(inner, log, meter), timeout=120.0)
