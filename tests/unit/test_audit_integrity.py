"""Dangling requests, interrupted markers, and the hash chain."""

import json
from pathlib import Path

from evolv.security.audit import AuditLog


def test_a_request_without_a_result_is_dangling(tmp_path):
    audit = AuditLog(Path(tmp_path) / "a.jsonl")
    audit.write("broker.request", run_id="r", method="GET", path="/pods")
    audit.write("broker.request", run_id="r", method="GET", path="/nodes")
    audit.write("broker.result", run_id="r", path="/nodes", status=200)
    dangling = audit.dangling("r")
    assert [d["path"] for d in dangling] == [
        "/pods"
    ], "the answered request is not dangling"


def test_a_denied_request_is_not_dangling(tmp_path):
    audit = AuditLog(Path(tmp_path) / "a.jsonl")
    audit.write("broker.request", run_id="r", method="GET", path="/secrets")
    audit.write("broker.denied", run_id="r", method="GET", path="/secrets", status=403)
    assert audit.dangling("r") == []


def test_startup_marks_leftovers_interrupted(tmp_path):
    audit = AuditLog(Path(tmp_path) / "a.jsonl")
    audit.write("broker.request", run_id="r", method="GET", path="/pods")
    assert audit.mark_interrupted() == 1
    marks = [r for r in audit.records() if r["event"] == "broker.interrupted"]
    assert marks and marks[0]["path"] == "/pods"
    # Marked, but not closed: the outcome is still unknown.
    assert [d["path"] for d in audit.dangling()] == ["/pods"]
    assert [i["path"] for i in audit.interrupted()] == ["/pods"]


def test_editing_a_middle_line_breaks_the_chain(tmp_path):
    """The v3 spec's hash chain: tamper anywhere, verification fails."""
    path = Path(tmp_path) / "a.jsonl"
    audit = AuditLog(path)
    for i in range(4):
        audit.write("broker.request", run_id="r", method="GET", path=f"/p{i}")
    assert AuditLog(path).verify() is True
    lines = path.read_text().splitlines()
    rec = json.loads(lines[1])
    rec["path"] = "/tampered"
    lines[1] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n")
    assert AuditLog(path).verify() is False


def test_deleting_a_middle_segment_breaks_the_history(tmp_path):
    """Segments are one chain: dropping one is tampering, not an absent file."""
    path = Path(tmp_path) / "audit.jsonl"
    audit = AuditLog(path, max_bytes=300)  # rotate after roughly one record
    for i in range(6):
        audit.write("broker.request", run_id="r", method="GET", path=f"/p{i}")
    segments = sorted(path.parent.glob("audit.jsonl.*"))
    assert len(segments) >= 3, f"rotation produced {len(segments)} segments"
    assert AuditLog(path, max_bytes=300).verify() is True, "intact history verifies"
    segments[1].unlink()
    assert (
        AuditLog(path, max_bytes=300).verify() is False
    ), "a missing segment is tampering"
