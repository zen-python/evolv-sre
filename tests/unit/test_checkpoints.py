"""Checkpoint retention: purge drops stale threads whole and keeps the rest."""

from __future__ import annotations

import sqlite3
import time

import ormsgpack
import pytest
from langgraph.graph import END, START, StateGraph

from evolv.memory.checkpoints import open_checkpointer, purge_all, purge_old

pytestmark = pytest.mark.anyio


async def _write_threads(db, threads):
    async with open_checkpointer(db) as saver:
        graph = StateGraph(dict)
        graph.add_node("step", lambda state: {"seen": True})
        graph.add_edge(START, "step")
        graph.add_edge("step", END)
        app = graph.compile(checkpointer=saver)
        for thread in threads:
            await app.ainvoke({}, {"configurable": {"thread_id": thread}})


def _age(db, thread, days):
    """Rewrite every checkpoint of THREAD with a `ts` DAYS in the past."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - days * 86400))
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT checkpoint_id, checkpoint FROM checkpoints WHERE thread_id=?", (thread,)
        ).fetchall()
        for checkpoint_id, blob in rows:
            payload = ormsgpack.unpackb(blob)
            payload["ts"] = stamp
            conn.execute(
                "UPDATE checkpoints SET checkpoint=? WHERE checkpoint_id=?",
                (ormsgpack.packb(payload), checkpoint_id),
            )
        conn.commit()
    finally:
        conn.close()


def _threads(db):
    conn = sqlite3.connect(db)
    try:
        return sorted({row[0] for row in conn.execute("SELECT thread_id FROM checkpoints")})
    finally:
        conn.close()


async def test_purge_drops_only_stale_threads(tmp_path):
    db = tmp_path / "checkpoints.db"
    await _write_threads(db, ["stale", "fresh"])
    _age(db, "stale", days=40)

    assert purge_old(db, retention_days=30) == 1
    assert _threads(db) == ["fresh"]


async def test_checkpoint_file_is_owner_only(tmp_path):
    db = tmp_path / "checkpoints.db"
    await _write_threads(db, ["t"])
    assert db.stat().st_mode & 0o777 == 0o600


def test_purge_tolerates_an_unreadable_checkpoint(tmp_path):
    db = tmp_path / "checkpoints.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE checkpoints (thread_id TEXT, checkpoint_ns TEXT, checkpoint_id TEXT,"
        " parent_checkpoint_id TEXT, type TEXT, checkpoint BLOB, metadata BLOB)"
    )
    conn.execute(
        "INSERT INTO checkpoints VALUES ('broken', '', 'c1', NULL, 'msgpack', ?, '{}')",
        (b"not msgpack",),
    )
    conn.commit()
    conn.close()

    # Unknown age is not old age: the thread survives rather than being guessed at.
    assert purge_old(db, retention_days=0) == 0
    assert _threads(db) == ["broken"]


async def test_purge_all_removes_the_store(tmp_path):
    db = tmp_path / "checkpoints.db"
    await _write_threads(db, ["t"])
    purge_all(db)
    assert not db.exists()
