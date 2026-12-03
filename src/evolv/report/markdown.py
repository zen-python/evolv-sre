"""Markdown export: postmortem skeleton. Unknown fields are marked TODO."""

from __future__ import annotations

from datetime import UTC, datetime

TODO = "TODO (operator)"


def render(
    rca: dict, evidence: list[dict], context: str, cluster_fp: str, symptom: str = ""
) -> str:
    rc = rca.get("root_cause") or {}
    fix = rca.get("suggested_fix") or {}
    cited = set(rca.get("evidence_ids") or [])
    lines = [
        f"# Postmortem: {rc.get('cls', 'unknown')} on {rc.get('resource', 'unknown')}",
        "",
        f"- Cluster: `{context}` (fingerprint `{cluster_fp}`)",
        f"- Detected: {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"- Status: {rca.get('status', 'conclusive')}",
        f"- Confidence: {str(rca.get('confidence', 'unknown')).upper()}",
        "",
        "## Timeline",
        "",
        f"- {datetime.now(UTC).isoformat(timespec='seconds')} agent run started",
        f"- Symptom reported: {symptom or TODO}",
        f"- Incident start: {TODO}",
        "",
        "## Impact",
        "",
        rca.get("blast_radius") or TODO,
        "",
        "## Root cause",
        "",
        rca.get("summary", ""),
        "",
        f"**Class:** `{rc.get('cls', '')}`  **Resource:** `{rc.get('resource', '')}`",
        "",
        rc.get("detail", ""),
        "",
        "### Ruled out",
        "",
        *[f"- {r}" for r in (rca.get("ruled_out") or [TODO])],
        "",
        "## Evidence",
        "",
        "| ID | Source | Cited | Excerpt |",
        "| --- | --- | --- | --- |",
    ]
    for e in evidence:
        excerpt = (e.get("excerpt") or "").replace("|", "\\|").replace("\n", " ")[:160]
        lines.append(
            f"| {e['id']} | {e['source']} | {'yes' if e['id'] in cited else ''} | {excerpt} |"
        )
    lines += [
        "",
        "## Proposed fix (not applied)",
        "",
        fix.get("description", ""),
        "",
    ]
    if fix.get("patch_diff"):
        lines += ["```diff", fix["patch_diff"], "```", ""]
    if fix.get("dry_run_command"):
        lines += ["Dry run:", "", "```sh", fix["dry_run_command"], "```", ""]
    lines += [
        "## Verification",
        "",
        *[f"- {s}" for s in (rca.get("verification_steps") or [TODO])],
        "",
    ]
    lines += ["## Rollback", "", rca.get("rollback_note") or TODO, ""]
    lines += ["## Action items", "", *[f"- [ ] {s}" for s in (rca.get("follow_ups") or [TODO])], ""]
    cost = rca.get("cost") or {}
    lines += [
        "## Cost",
        "",
        f"steps {cost.get('steps', 0)}, tool calls {cost.get('tool_calls', 0)}, "
        f"tokens {cost.get('tokens', 0)}",
        "",
    ]
    return "\n".join(lines)
