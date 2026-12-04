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
    def __init__(self, path: Path, max_bytes: int = 64 * 1024 * 1024) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._last = self._tail_hash()
        self._denials: dict[str, int] = {}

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
            self._maybe_rotate()
            rec = {"ts": _now(), "event": event, **fields, "prev": self._last}
            rec["hash"] = hashlib.sha256(
                (self._last + _canonical(rec)).encode()
            ).hexdigest()
            self._last = rec["hash"]
            self._maybe_rotate()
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

    def dangling(self, run_id: str | None = None) -> list[dict]:
        """Requests with no result line: in doubt, never success.

        A write-ahead request that never got a result is either still in flight or
        was interrupted by a crash. Either way it is not evidence of a successful
        call, so the reconciliation and the zero-mutation report list it apart.
        """
        pending: dict[str, dict] = {}
        for rec in self.records():
            if run_id is not None and rec.get("run_id") != run_id:
                continue
            event = rec.get("event")
            if event == "broker.interrupted":
                # The request stays in doubt: its marker does not close it.
                continue
            key = f"{rec.get('run_id')}|{rec.get('path')}"
            if event == "broker.request":
                pending[key] = rec
            elif event in ("broker.result", "broker.denied"):
                pending.pop(key, None)
        return list(pending.values())

    def interrupted(self, run_id: str | None = None) -> list[dict]:
        """Requests whose outcome is unknown: marked at startup, never a success.

        Separate from `dangling()`: a dangling request may still be in flight, an
        interrupted one was in doubt when a new process started. Neither counts as a
        successful call, and the report lists both.
        """
        return [
            r
            for r in self.records()
            if r.get("event") == "broker.interrupted"
            and (run_id is None or r.get("run_id") == run_id)
        ]

    def mark_interrupted(self, run_id: str | None = None) -> int:
        """Mark leftovers from a crash at startup; returns how many were marked."""
        marked = 0
        for rec in self.dangling(run_id):
            self.write(
                "broker.interrupted",
                run_id=rec.get("run_id"),
                path=rec.get("path"),
                requested_ts=rec.get("ts"),
                reason="no result line at startup",
            )
            marked += 1
        return marked

    def segments(self) -> list[Path]:
        """This log and its rotated segments, oldest first.

        The rotated name is the timestamp, so lexicographic order is chronological;
        `-001`-style suffixes from two rotations in one second keep that true.
        """
        rotated = sorted(self.path.parent.glob(f"{self.path.name}.*"))
        return [*rotated, self.path]

    def verify(self) -> bool:
        """Verify the whole history: every segment, chained to the one before it."""
        prev = GENESIS
        for segment in self.segments():
            ok, prev = self._verify_segment(segment, prev)
            if not ok:
                return False
        return True

    def _verify_segment(self, path: Path, prev: str) -> tuple[bool, str]:
        if not path.exists():
            return True, prev
        with path.open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                claimed = rec.pop("hash")
                if rec.get("prev") != prev:
                    return False, prev
                if (
                    hashlib.sha256((prev + _canonical(rec)).encode()).hexdigest()
                    != claimed
                ):
                    return False, prev
                prev = claimed
        return True, prev

    def _maybe_rotate(self) -> None:
        """Bound the log. A rotated file is a closed segment; the next one links to it.

        The first record of the new segment carries the previous segment's last hash
        as `prev`, so the segments form one chain and deleting or truncating a whole
        segment makes verify() fail rather than pass vacuously.
        """
        try:
            if self.path.stat().st_size < max(self.max_bytes, 1):
                return
        except OSError:
            return
        from datetime import UTC, datetime

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        rotated = self.path.with_name(f"{self.path.name}.{stamp}")
        seq = 0
        while rotated.exists():  # two rotations inside one microsecond must not collide
            seq += 1
            rotated = self.path.with_name(f"{self.path.name}.{stamp}-{seq:03d}")
        self.path.rename(rotated)
        # Keep self._last: the next record's `prev` points into the rotated segment,
        # so the segments form one chain. The marker is written inline, not by
        # calling write(), which would re-enter rotation.
        rec = {
            "ts": _now(),
            "event": "audit.segment",
            "run_id": "-",
            "previous": rotated.name,
            "prev": self._last,
        }
        rec["hash"] = hashlib.sha256(
            (self._last + _canonical(rec)).encode()
        ).hexdigest()
        self._last = rec["hash"]
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(_canonical(rec) + "\n")

    def denied_summary(self) -> dict[str, int]:
        """Repeated denials as counts: one line per reason and status, not per request."""
        counts: dict[str, int] = {}
        for rec in self.records():
            if rec.get("event") != "broker.denied":
                continue
            key = f"{rec.get('status')}:{rec.get('reason', '')[:60]}"
            counts[key] = counts.get(key, 0) + 1
        return counts

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [
            json.loads(line)
            for line in self.path.read_text().splitlines()
            if line.strip()
        ]


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _key_path() -> Path:
    from evolv.config import settings

    return settings().home / "audit.key"


def install_key() -> bytes:
    """A random per-install key, created 0600 on first use and reused afterwards."""
    path = _key_path()
    if path.exists():
        return path.read_bytes()
    import secrets

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        key = secrets.token_bytes(32)
        fh.write(key)
    return key


def hmac_digest(value: str, key: bytes | None = None) -> str:
    """Keyed digest for audit fields that must not be logged in clear."""
    import hmac

    return hmac.new(key or install_key(), value.encode(), hashlib.sha256).hexdigest()[
        :16
    ]
