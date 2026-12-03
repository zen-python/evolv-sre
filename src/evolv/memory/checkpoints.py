"""Checkpoint persistence with restrictive permissions and retention."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any


def _harden(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        os.chmod(path, 0o600)


def _checkpoint_epoch(blob: bytes | str | None) -> float | None:
    """The checkpoint's `ts` as epoch seconds; None when absent or unreadable."""
    from datetime import datetime

    try:
        import ormsgpack

        data = ormsgpack.unpackb(blob) if isinstance(blob, bytes) else json.loads(blob)
        ts = data.get("ts")
        return datetime.fromisoformat(ts).timestamp() if ts else None
    except Exception:  # an unreadable row is treated as unknown age
        return None


@asynccontextmanager
async def open_checkpointer(path: Path) -> AsyncIterator[Any]:
    """AsyncSqliteSaver, imported lazily so headless runs skip it."""
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    _harden(path)
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        yield saver
    _harden(path)


def purge_old(path: Path, retention_days: int) -> int:
    """Drop threads whose newest checkpoint is older than the window.

    langgraph stores JSON payloads in `checkpoints` and `writes`; a thread is
    removed whole so a resumed run never sees half a history.
    """
    if not path.exists():
        return 0
    cutoff = time.time() - retention_days * 86400
    conn = sqlite3.connect(path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "checkpoints" not in tables:
            return 0
        # `checkpoint` is a msgpack blob (`{"ts": <iso>, ...}`), not JSON, so the
        # age is read per row: the newest checkpoint of each thread decides.
        newest: dict[str, float | None] = {}
        for thread, blob in conn.execute("SELECT thread_id, checkpoint FROM checkpoints"):
            ts = _checkpoint_epoch(blob)
            if ts is None or ts > (newest.get(thread) or float("-inf")):
                newest[thread] = ts
        # A checkpoint without a timestamp is kept: unknown age is not old age.
        stale = [t for t, ts in newest.items() if t and ts is not None and ts < cutoff]
        for thread in stale:
            conn.execute("DELETE FROM checkpoints WHERE thread_id=?", (thread,))
            if "writes" in tables:
                conn.execute("DELETE FROM writes WHERE thread_id=?", (thread,))
        conn.commit()
        return len(stale)
    finally:
        conn.close()


def purge_all(path: Path) -> None:
    if path.exists():
        path.unlink()
