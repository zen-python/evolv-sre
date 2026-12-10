"""A typed reference to one cluster object, below every layer that needs it.

The scanner names a workload, the fix gate names a target, and the report and TUI both
render them. It lives here rather than in `graph/fix.py` so the scanner can use it
without importing the graph — the graph will import the scanner, and a cycle there would
be invisible until something failed to load.
"""

from __future__ import annotations

from pydantic import BaseModel


class ObjRef(BaseModel):
    kind: str
    name: str
    namespace: str = ""
    uid: str = ""
    resource_version: str = ""

    def key(self) -> str:
        """What identifies the object across refreshes: its uid, else kind/namespace/name."""
        if self.uid:
            return self.uid
        return f"{self.kind}/{self.namespace}/{self.name}"

    def __str__(self) -> str:
        return f"{self.kind.lower()}/{self.name}"
