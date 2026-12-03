"""Append-only JSONL audit log with a hash chain, separate from checkpoints."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def _canonical(rec: dict) -> str:
    return json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str)


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._last = self._tail_hash()

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = GENESIS
        with self.path.open() as fh:
            for line in fh:
                if line.strip():
                    last = json.loads(line).get("hash", last)
        return last

    def write(self, event: str, **fields: Any) -> dict:
        with self._lock:
            rec = {"ts": _now(), "event": event, **fields, "prev": self._last}
            rec["hash"] = hashlib.sha256((self._last + _canonical(rec)).encode()).hexdigest()
            self._last = rec["hash"]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a") as fh:
                fh.write(_canonical(rec) + "\n")
            return rec

    def tools_for(self, run_id: str) -> list[str]:
        """Which tools this run called, derived from the record, never from the model.

        Every broker request records the path it fetched and, for sandboxed code, the
        tool that asked (`x-tool`). The report lists promoted tools by name and
        collapses the built-in API reads to a single `broker` entry.
        """
        if not self.path.exists():
            return []
        promoted: list[str] = []
        broker = False
        with self.path.open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("run_id") != run_id or rec.get("event") != "broker.request":
                    continue
                tool = rec.get("tool")
                if tool and tool != "sandbox":
                    if tool not in promoted:
                        promoted.append(tool)
                elif tool == "sandbox":
                    # A script the agent wrote ran against the cluster: say so by the
                    # name it is audited under instead of folding it into "broker".
                    if "sandbox" not in promoted:
                        promoted.append("sandbox")
                else:
                    broker = True
        return promoted + (["broker"] if broker else [])

    def verify(self) -> bool:
        prev = GENESIS
        with self.path.open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                claimed = rec.pop("hash")
                if rec.get("prev") != prev:
                    return False
                if hashlib.sha256((prev + _canonical(rec)).encode()).hexdigest() != claimed:
                    return False
                prev = claimed
        return True

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()
