"""Stream coalescing. Producers call add(); a 30 fps pump hands batches to a sink.

Kept UI-agnostic so the batching rule (spec 9: about 30 fps, never one repaint per
token) is testable without a terminal.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

FRAME_S = 1 / 30


@dataclass
class StreamBuffer:
    """Bounded line buffer with a monotonic sequence, so the view can skip frames."""

    max_chars: int = 60_000
    _chunks: list[str] = field(default_factory=list)
    _pending: list[str] = field(default_factory=list)
    _size: int = 0
    seq: int = 0
    last_flush: float = 0.0
    next_frame: float = 0.0

    def add(self, chunk: str) -> None:
        if not chunk:
            return
        self._pending.append(chunk)

    def flush(self, sink: Callable[[str], None], now: float | None = None) -> bool:
        """Hand pending text to sink at most once per frame. True when it did.

        The frame clock starts at the first flush and advances by exactly one frame,
        so a producer that ticks faster than the frame rate cannot starve the view and
        one that ticks slower flushes on every call.
        """
        if not self._pending:
            return False
        now = time.monotonic() if now is None else now
        if self.next_frame and now < self.next_frame:
            return False
        text = "".join(self._pending)
        self._pending.clear()
        self.next_frame = now + FRAME_S
        self.last_flush = now
        self.seq += 1
        self._chunks.append(text)
        self._size += len(text)
        while self._size > self.max_chars and len(self._chunks) > 1:
            self._size -= len(self._chunks.pop(0))
        sink(self.text())
        return True

    def text(self) -> str:
        return "".join(self._chunks)

    def clear(self) -> None:
        self._chunks.clear()
        self._pending.clear()
        self._size = 0
        self.seq += 1


class StreamPump:
    """Drains a langgraph astream of (mode, chunk) into events and text.

    `updates` become node events; `messages` chunks become assistant text. Custom
    payloads are forwarded as-is. The consumer decides what to show.
    """

    def __init__(self, on_event: Callable[[str], None], on_text: Callable[[str], None]) -> None:
        self.on_event = on_event
        self.on_text = on_text
        self.nodes: list[str] = []

    def handle(self, mode: str, chunk: object) -> None:
        if mode == "updates" and isinstance(chunk, dict):
            for node in chunk:
                if node.startswith("__"):
                    continue
                self.nodes.append(node)
                self.on_event(node)
        elif mode == "messages" and isinstance(chunk, tuple) and len(chunk) == 2:
            msg = chunk[0]
            content = getattr(msg, "content", "")
            if isinstance(content, str) and content:
                self.on_text(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        self.on_text(part["text"])
        elif mode == "custom":
            self.on_event(str(chunk))
