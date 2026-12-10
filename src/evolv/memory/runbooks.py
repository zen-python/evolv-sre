"""Runbook memory: structured fields only, never raw cluster text."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

STOPWORDS = {"the", "a", "an", "of", "in", "on", "is", "are", "and", "or", "to", "for", "with"}


# Bumped when the classification changes: a stored runbook keeps the version
# it was written with, so a miss is visible rather than silent.
SIGNATURE_VERSION = 2


def signature(kind: str, reason: str, error_class: str) -> str:
    """Deterministic failure signature: never derived from free model text.

    The version is part of the key. When the classification changes — as it did when
    `crash_exit_137` became `crash_exit` — a stored runbook is not silently missed as if
    it had never been written: its signature carries the older version, and
    `signature_version_of` says so.
    """
    norm = lambda s: re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")  # noqa: E731
    return f"v{SIGNATURE_VERSION}|{norm(kind)}|{norm(reason)}|{norm(error_class)}"


def signature_version_of(signature_text: str) -> int | None:
    """The version a stored signature was written with, or None if it carries none."""
    match = re.match(r"^v(\d+)\|", signature_text or "")
    return int(match.group(1)) if match else None


@dataclass
class Runbook:
    cluster_fp: str
    signature: str
    symptom: str
    root_cause_class: str
    evidence_summary: str
    tools_used: list[str] = field(default_factory=list)
    verified: bool = False
    pinned: bool = False
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    uses: int = 0
    id: int | None = None

    def confidence(self, now: float | None = None) -> float:
        """Decays with age; verified runbooks decay slower and never below 0.5."""
        now = now or time.time()
        age_days = max(0.0, (now - self.created_at) / 86400)
        half_life = 180 if self.verified else 30
        base = 0.5 ** (age_days / half_life)
        return max(base, 0.5) if self.verified else base


class RunbookStore(Protocol):
    def upsert(self, rb: Runbook) -> int: ...
    def retrieve(
        self, cluster_fp: str, signature: str, symptom: str, limit: int = 3
    ) -> list[Runbook]: ...
    def verify(self, rb_id: int, pinned: bool = False) -> None: ...
    def delete(self, rb_id: int) -> None: ...
    def all(self, cluster_fp: str | None = None) -> list[Runbook]: ...


SCHEMA = """
CREATE TABLE IF NOT EXISTS runbooks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cluster_fp TEXT NOT NULL,
  signature TEXT NOT NULL,
  symptom TEXT NOT NULL,
  root_cause_class TEXT NOT NULL,
  evidence_summary TEXT NOT NULL,
  tools_used TEXT NOT NULL DEFAULT '[]',
  verified INTEGER NOT NULL DEFAULT 0,
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  last_used REAL NOT NULL,
  uses INTEGER NOT NULL DEFAULT 0,
  UNIQUE(cluster_fp, signature)
);
CREATE VIRTUAL TABLE IF NOT EXISTS runbooks_fts USING fts5(
  symptom, root_cause_class, evidence_summary, content='runbooks', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS runbooks_ai AFTER INSERT ON runbooks BEGIN
  INSERT INTO runbooks_fts(rowid, symptom, root_cause_class, evidence_summary)
  VALUES (new.id, new.symptom, new.root_cause_class, new.evidence_summary);
END;
CREATE TRIGGER IF NOT EXISTS runbooks_au AFTER UPDATE ON runbooks BEGIN
  INSERT INTO runbooks_fts(runbooks_fts, rowid, symptom, root_cause_class, evidence_summary)
  VALUES ('delete', old.id, old.symptom, old.root_cause_class, old.evidence_summary);
  INSERT INTO runbooks_fts(rowid, symptom, root_cause_class, evidence_summary)
  VALUES (new.id, new.symptom, new.root_cause_class, new.evidence_summary);
END;
CREATE TRIGGER IF NOT EXISTS runbooks_ad AFTER DELETE ON runbooks BEGIN
  INSERT INTO runbooks_fts(runbooks_fts, rowid, symptom, root_cause_class, evidence_summary)
  VALUES ('delete', old.id, old.symptom, old.root_cause_class, old.evidence_summary);
END;
"""


class SqliteRunbookStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def upsert(self, rb: Runbook) -> int:
        cur = self.conn.execute(
            """INSERT INTO runbooks (cluster_fp, signature, symptom, root_cause_class,
                 evidence_summary, tools_used, verified, pinned, created_at, last_used, uses)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(cluster_fp, signature) DO UPDATE SET
                 symptom=excluded.symptom, root_cause_class=excluded.root_cause_class,
                 evidence_summary=excluded.evidence_summary, tools_used=excluded.tools_used,
                 last_used=excluded.last_used, uses=runbooks.uses+1""",
            (
                rb.cluster_fp,
                rb.signature,
                rb.symptom,
                rb.root_cause_class,
                rb.evidence_summary,
                json.dumps(rb.tools_used),
                int(rb.verified),
                int(rb.pinned),
                rb.created_at,
                rb.last_used,
                rb.uses,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def retrieve(
        self, cluster_fp: str, signature: str, symptom: str, limit: int = 3
    ) -> list[Runbook]:
        exact = self._rows(
            "SELECT * FROM runbooks WHERE cluster_fp=? AND signature=?", (cluster_fp, signature)
        )
        if exact:
            return exact[:limit]
        terms = [t for t in re.findall(r"[a-z0-9]+", symptom.lower()) if t not in STOPWORDS]
        if not terms:
            return []
        query = " OR ".join(terms[:12])
        try:
            rows = self._rows(
                """SELECT r.* FROM runbooks_fts f JOIN runbooks r ON r.id=f.rowid
                   WHERE runbooks_fts MATCH ? AND r.cluster_fp=?
                   ORDER BY bm25(runbooks_fts) LIMIT ?""",
                (query, cluster_fp, limit),
            )
        except sqlite3.OperationalError:
            return []
        return rows

    def _rows(self, sql: str, args: tuple) -> list[Runbook]:
        out = []
        for row in self.conn.execute(sql, args):
            d = dict(row)
            d["tools_used"] = json.loads(d["tools_used"])
            d["verified"] = bool(d["verified"])
            d["pinned"] = bool(d["pinned"])
            out.append(Runbook(**d))
        return out

    def verify(self, rb_id: int, pinned: bool = False) -> None:
        self.conn.execute(
            "UPDATE runbooks SET verified=1, pinned=? WHERE id=?", (int(pinned), rb_id)
        )
        self.conn.commit()

    def delete(self, rb_id: int) -> None:
        self.conn.execute("DELETE FROM runbooks WHERE id=?", (rb_id,))
        self.conn.commit()

    def all(self, cluster_fp: str | None = None) -> list[Runbook]:
        if cluster_fp:
            return self._rows(
                "SELECT * FROM runbooks WHERE cluster_fp=? ORDER BY created_at DESC", (cluster_fp,)
            )
        return self._rows("SELECT * FROM runbooks ORDER BY created_at DESC", ())


def as_hint(rb: Runbook, now: float | None = None) -> dict:
    """What the planner sees: a hint with age and status, never a fact."""
    d = asdict(rb)
    d["confidence"] = round(rb.confidence(now), 3)
    d["status"] = "verified" if rb.verified else "unverified"
    return d
