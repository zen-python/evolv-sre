"""Promotion pipeline: criteria, automated gates, commit. A human decides."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from evolv.security.ast_lint import lint_script
from evolv.tools.manifest import Manifest, Provenance, ToolRegistry, sha256_file

MAX_SCRIPT_BYTES = 20_000
HARDCODED = re.compile(r"[\"'](?:[a-z0-9-]+\.[a-z0-9.-]+|[a-z0-9-]{3,}-[a-z0-9-]{3,})[\"']")


@dataclass
class Candidate:
    name: str
    description: str
    script: str
    params: dict[str, Param]  # noqa: F821
    api_calls: list[str]
    incident: str
    cluster_fp: str
    model: str
    cited_in_rca: bool
    fixture: dict | None = None
    original_output: str = ""

    def meets_criteria(self, registry: ToolRegistry) -> tuple[bool, list[str]]:
        reasons = []
        if not self.cited_in_rca:
            reasons.append("script output was not cited in the final RCA")
        if not self.params:
            reasons.append("script is not parameterized")
        if HARDCODED.search(self.script):
            reasons.append("script hard-codes cluster-specific names")
        if self.name in registry.scan():
            reasons.append("a tool with this name already exists")
        return (not reasons, reasons)


@dataclass
class GateReport:
    passed: bool
    results: dict[str, str] = field(default_factory=dict)
    fixture_stdout: str = ""

    def summary(self) -> str:
        return "\n".join(f"{k}: {v}" for k, v in self.results.items())


async def run_gates(cand: Candidate, sandbox_runner) -> GateReport:
    """Automated gates before human review. sandbox_runner(spec, workdir) -> result."""
    res: dict[str, str] = {}
    lint = lint_script(cand.script)
    res["lint"] = "pass" if lint.ok else lint.message()
    res["size"] = "pass" if len(cand.script) <= MAX_SCRIPT_BYTES else "script too large"
    res["api_calls"] = "pass" if cand.api_calls else "no api_calls declared"
    fixture_stdout = ""
    if cand.fixture is not None:
        import tempfile

        from evolv.sandbox.runner import SandboxSpec

        with tempfile.TemporaryDirectory() as td:
            Path(td, "run.py").write_text(cand.script)
            Path(td, "fixture.json").write_text(json.dumps(cand.fixture))
            spec = SandboxSpec(
                script=cand.script, broker_addr="unix:///nonexistent", wall_clock_s=10
            )
            result = await sandbox_runner(spec, Path(td))
            fixture_stdout = result.stdout
            res["fixture_replay"] = (
                "pass" if result.ok else f"exit {result.exit_code}: {result.stderr[:300]}"
            )
    else:
        res["fixture_replay"] = "skipped: no fixture recorded"
    passed = all(v.startswith("pass") for v in res.values())
    return GateReport(passed, res, fixture_stdout)


def _git(tools_dir: Path, *args: str) -> None:
    tools_dir.mkdir(parents=True, exist_ok=True)
    if not (tools_dir / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=tools_dir, check=True)
    subprocess.run(["git", *args], cwd=tools_dir, check=True, capture_output=True)


def commit_tool(
    registry: ToolRegistry, manifest: Manifest, script: str, approver: str, audit
) -> Path:
    """Write, git-commit and rescan. The registry refuses a hash mismatch."""
    d = registry.write(manifest, script)
    _git(registry.root, "add", manifest.name)
    _git(
        registry.root,
        "-c",
        f"user.name={approver}",
        "-c",
        "user.email=agent@localhost",
        "commit",
        "-q",
        "-m",
        f"promote {manifest.name} {manifest.version} approved by {approver}\n\n"
        f"sha256: {sha256_file(d / manifest.entrypoint)}\nincident: {manifest.provenance.incident}",
    )
    audit.write(
        "tool.promoted",
        tool=manifest.name,
        version=manifest.version,
        approver=approver,
        sha256=manifest.sha256,
        incident=manifest.provenance.incident,
    )
    return d


def provenance(incident: str, cluster_fp: str, approver: str, model: str) -> Provenance:
    from evolv.tools.manifest import now_iso

    return Provenance(
        incident=incident,
        cluster_fp=cluster_fp,
        approved_by=approver,
        approved_at=now_iso(),
        model=model,
    )
