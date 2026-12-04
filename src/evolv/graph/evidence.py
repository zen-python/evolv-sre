"""Evidence handling: untrusted envelope, truncation, loop detection, validation."""

from __future__ import annotations

import hashlib
import json
from typing import Any

ENVELOPE_OPEN = "<<<UNTRUSTED-DATA source={source} id={id}>>>"
ENVELOPE_CLOSE = "<<<END-UNTRUSTED-DATA>>>"


def evidence_id(source: str, payload: Any) -> str:
    h = hashlib.sha256(f"{source}:{json.dumps(payload, sort_keys=True, default=str)}".encode())
    return f"E{h.hexdigest()[:8]}"


def evidence_ref(evidence: list[dict], source: str, payload: Any) -> tuple[str, str]:
    """(short id, content hash) for a new evidence item.

    A run's ledger is small, so it gets readable ids in production order - `E1`,
    `E2` - while the content hash is still recorded as `sha` so the same observation
    is recognisable across runs. Ids are unique within a ledger; a repeat observation
    is a new item with a new number.
    """
    short = f"E{len(evidence) + 1}"
    return short, evidence_id(source, payload)


def truncate(text: str, limit: int = 2000) -> str:
    """Head and tail with a marker, so both the start and the end survive."""
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head - 40
    return f"{text[:head]}\n...[truncated {len(text) - limit} chars]...\n{text[-tail:]}"


def wrap_untrusted(source: str, eid: str, payload: str) -> str:
    """Every tool result reaches the model inside this envelope, as data."""
    return f"{ENVELOPE_OPEN.format(source=source, id=eid)}\n{payload}\n{ENVELOPE_CLOSE}"


def call_key(tool: str, args: dict) -> str:
    return f"{tool}:{json.dumps(args, sort_keys=True, default=str)}"


def is_repeat(seen: list[str], tool: str, args: dict) -> bool:
    return call_key(tool, args) in seen


def validate_rca(rca: dict, evidence: list[dict]) -> list[str]:
    """Deterministic gate: every claim must cite existing, supporting evidence."""
    errors: list[str] = []
    ids = {e["id"] for e in evidence}
    cited = rca.get("evidence_ids") or []
    # A `healthy` verdict asserts no fault, so it need not cite a fault's evidence.
    if rca.get("evidence_ids") is None and (rca.get("root_cause") or {}).get("cls") != "healthy":
        errors.append("RCA cites no evidence ids")
    missing = [c for c in cited if c not in ids]
    if missing:
        errors.append(f"RCA cites unknown evidence ids: {missing}")
    # Confidence is computed from the checklist (graph/confidence.py), never parsed
    # from the model, so there is no number to validate here.
    from evolv.graph.triage import TAXONOMY

    rc = rca.get("root_cause") or {}
    if not rc.get("cls") or not rc.get("detail"):
        errors.append("root_cause needs a class and a detail")
    elif rc["cls"] not in TAXONOMY:
        errors.append(f"root_cause class {rc['cls']!r} is not in the failure taxonomy")
    fix = rca.get("suggested_fix") or {}
    if not fix.get("description") and rc.get("cls") != "healthy":
        errors.append("suggested_fix needs a description")
    if not rca.get("summary"):
        errors.append("summary is required")
    # Subject check: a real id cited for another object is still a wrong citation.
    from evolv.graph.subjects import parse_target, supports

    cited_ev = [e for e in evidence if e["id"] in cited]
    subjects = [ref for e in cited_ev for ref in (e.get("subjects") or [])]
    target = rca.get("target_ref") or parse_target(
        rc.get("resource") or "", (rc.get("namespace") or "")
    )
    # Fail closed: a citation whose evidence names no object cannot be checked against
    # the target, so it is a rejection, not a weaker verdict. A tool that forgets to
    # record subjects must break the gate loudly rather than pass quietly.
    if rc.get("cls") != "healthy" and cited:
        unscoped = [e["id"] for e in cited_ev if not e.get("subjects")]
        if unscoped:
            errors.append(f"cited evidence has no subject_refs: {unscoped}")
        elif not supports(subjects, target, rc.get("resource") or ""):
            errors.append(
                f"cited evidence subject is not {rc.get('resource')} or its owner chain: "
                f"{subjects[:4]}"
            )
    # Support check: the cited excerpts must mention the resource or the class.
    resource = (rc.get("resource") or "").split("/")[-1]
    excerpts = " ".join(e["excerpt"] for e in evidence if e["id"] in cited).lower()
    if rc.get("cls") == "healthy":
        return errors
    if resource and resource.lower() not in excerpts and (rc.get("cls") or "") not in excerpts:
        errors.append(f"cited evidence does not mention {resource} or {rc.get('cls')}")
    return errors
