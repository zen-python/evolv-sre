"""synthesize_and_sandbox: a one-shot script only when T0 and T1 cannot see."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from evolv.config import settings
from evolv.graph.evidence import evidence_id, truncate
from evolv.graph.state import AgentState
from evolv.graph.subjects import from_paths
from evolv.security.ast_lint import lint_script

SCRIPT_PROMPT = """\
Capability gap: {gap}
Symptom: {symptom}; namespace {namespace}; target {target}
Evidence so far:
{evidence}

Write a single Python script that closes this gap. It runs in a sandbox with no
network and no credentials. It may only import: k8s_ro, json, datetime, collections,
re, math, statistics, itertools, ipaddress, typing, dataclasses.
Use `import k8s_ro` and call `k8s_ro.get("/api/v1/...")`, `k8s_ro.list(path)`,
`k8s_ro.paginate(path)`, `k8s_ro.pick(obj, "path.to.field")`. Print JSON to stdout.
No eval, exec, open, __import__, dunder attributes, or non-literal getattr.
At most 200 lines. Parameterize names; never hard-code cluster-specific values.

Return JSON only: {{"name": "snake_case_tool_name", "description": "...",
 "params": {{"namespace": {{"type": "string", "required": true}}}},
 "api_calls": ["GET /apis/networking.k8s.io/v1/namespaces/{{ns}}/networkpolicies"],
 "code": "..."}}
{repair}
"""


def make_synthesize(deps: Any):
    async def synthesize_and_sandbox(state: AgentState) -> dict:
        attempts = state.get("repair_attempts", 0)
        repair = ""
        if state.get("validation_errors"):
            repair = "Previous attempt failed; fix exactly this:\n" + "\n".join(
                state["validation_errors"]
            )
        prompt = SCRIPT_PROMPT.format(
            gap=state.get("capability_gap") or "no baseline tool covers this",
            symptom=state.get("symptom", ""),
            namespace=state.get("namespace", "default"),
            target=state.get("target", "-"),
            evidence=truncate(
                json.dumps(state.get("evidence", [])[-6:], default=str), 3000
            ),
            repair=repair,
        )
        out = await deps.llm_json(prompt, state, key="script")
        code = out.get("code", "")
        lint = lint_script(code)
        if not lint.ok:
            refused = {
                "code": code,
                "exit_code": None,
                "stdout": "",
                "stderr": lint.message(),
                "evidence_ids": [],
            }
            return {
                "ephemeral_scripts": [refused],
                "public_scripts": [{**refused, "code": "(refused by lint)"}],
                "repair_attempts": attempts + 1,
                "validation_errors": list(lint.errors),
                "steps": 1,
            }
        result = await deps.run_sandbox(code)
        sha = evidence_id(f"script:{out.get('name')}", {"stdout": result.stdout})
        eid = f"E{len(state.get('evidence') or []) + 1}"
        script = {
            "code": code,
            "stdout": truncate(result.stdout, 4000),
            "stderr": truncate(result.stderr, 2000),
            "exit_code": result.exit_code,
            "evidence_ids": [eid],
            "name": out.get("name", ""),
            "description": out.get("description", ""),
            "params": out.get("params", {}),
            "api_calls": out.get("api_calls", []),
            "isolation": result.isolation,
        }
        return {
            "ephemeral_scripts": [script],
            "public_scripts": [{**script, "isolation": result.isolation}],
            "evidence": [
                {
                    "id": eid,
                    "source": f"T2:{out.get('name', 'script')}",
                    "tier": "T2",
                    "tool_call_id": "sandbox",
                    "excerpt": truncate(result.stdout, 2000),
                    "sha": sha,
                    "subjects": from_paths(
                        deps.script_paths() if hasattr(deps, "script_paths") else []
                    ),
                }
            ],
            "repair_attempts": 0 if result.ok else attempts + 1,
            "validation_errors": [] if result.ok else [truncate(result.stderr, 500)],
            "steps": 1,
            "notes": [
                *state.get("notes", []),
                f"sandbox exit {result.exit_code} ({result.isolation})",
            ],
        }

    return synthesize_and_sandbox


async def run_sandbox_script(code: str, broker_addr: str) -> Any:
    from evolv.sandbox.runner import SandboxSpec, run_script

    with tempfile.TemporaryDirectory(prefix="evolv-") as td:
        Path(td, "run.py").write_text(code)
        spec = SandboxSpec(
            script=code,
            broker_addr=broker_addr,
            wall_clock_s=settings().sandbox_wall_clock_s,
        )
        return await run_script(spec, Path(td))
