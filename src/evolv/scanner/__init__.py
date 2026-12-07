"""Read-only detection: what is wrong in a cluster, one finding per failing object.

The scanner is the layer UX-3 adds. It shares its classification rules with
`triage_snapshot` (SPEC-v3.1 §2.1) so that what the screen shows and what the agent
diagnoses cannot disagree, and it writes nothing: it reads through the broker and
returns data.
"""

from evolv.scanner.model import Finding, severity_for

__all__ = ["Finding", "severity_for"]
