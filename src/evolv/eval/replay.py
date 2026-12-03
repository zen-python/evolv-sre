"""Record and replay model calls.

A run is a JSON file: the scenario and attempt it covers, then one entry per model
call in order, carrying the prompt (as a digest and as text) and the parsed reply.
Replaying swaps `Runtime._llm` for `RecordedModel`, so the graph executes for real
while CI needs neither a cluster nor a paid model (SPEC 15, determinism aids).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class ReplayExhausted(AssertionError):
    """The run asked for more model calls than were recorded, or a prompt drifted."""


class _Reply:
    def __init__(self, content: str) -> None:
        self.content = content


def digest(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:16]


def exchange(prompt: str, reply: dict) -> dict:
    """One recorded model call."""
    return {"prompt_sha": digest(prompt), "prompt": prompt, "reply": reply}


class RecordedModel:
    """Replays replies in order; with `inner` it records a live model instead."""

    def __init__(self, exchanges: list[dict] | None = None, inner: Any = None) -> None:
        self.exchanges = list(exchanges or [])
        self.inner = inner
        self.calls: list[str] = []

    async def ainvoke(self, messages) -> Any:
        prompt = messages[-1].content
        self.calls.append(prompt)
        if self.inner is not None:
            reply = await self.inner.ainvoke(messages)
            self.exchanges.append(exchange(prompt, json.loads(str(reply.content))))
            return reply
        if not self.exchanges:
            raise ReplayExhausted(f"no reply recorded for prompt: {prompt[:200]}")
        recorded = self.exchanges.pop(0)
        if recorded["prompt_sha"] != digest(prompt):
            raise ReplayExhausted(
                f"prompt drifted at call {len(self.calls)}: "
                f"recorded {recorded['prompt_sha']}, got {digest(prompt)}"
            )
        return _Reply(json.dumps(recorded["reply"]))

    def as_run(self, scenario: str, attempt: int = 1) -> dict:
        return {"scenario": scenario, "attempt": attempt, "exchanges": self.exchanges}


def load_run(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def save_run(path: Path, run: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2, default=str) + "\n")
    return path
