"""Promoted tools are data: a manifest plus a script, hash-pinned, never imported."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,48}$")
API_CALL_RE = re.compile(r"^GET /\S+$")


class Param(BaseModel):
    type: Literal["string", "integer", "boolean"] = "string"
    required: bool = False
    description: str = ""


class Provenance(BaseModel):
    incident: str
    cluster_fp: str
    approved_by: str
    approved_at: str
    model: str


class Manifest(BaseModel):
    name: str
    version: str = "1.0.0"
    description: str
    params: dict[str, Param] = Field(default_factory=dict)
    entrypoint: str = "run.py"
    sha256: str
    api_calls: list[str] = Field(default_factory=list)
    provenance: Provenance
    fixtures: list[str] = Field(default_factory=list)
    disabled: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("name must be snake_case, 3-49 chars")
        return v

    @field_validator("api_calls")
    @classmethod
    def _calls(cls, v: list[str]) -> list[str]:
        for call in v:
            if not API_CALL_RE.match(call):
                raise ValueError(f"api_calls entries must be 'GET <path>': {call}")
        return v

    @field_validator("entrypoint")
    @classmethod
    def _entry(cls, v: str) -> str:
        if "/" in v or not v.endswith(".py"):
            raise ValueError("entrypoint must be a plain .py filename")
        return v

    def tool_schema(self) -> dict:
        props = {k: {"type": p.type, "description": p.description} for k, p in self.params.items()}
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": [k for k, p in self.params.items() if p.required],
            },
        }


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ToolRegistry:
    """Scans ~/.evolv/tools on every turn; a hash mismatch refuses the tool."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._tools: dict[str, tuple[Manifest, Path]] = {}
        self._errors: dict[str, str] = {}

    def scan(self) -> dict[str, tuple[Manifest, Path]]:
        self._tools, self._errors = {}, {}
        if not self.root.exists():
            return self._tools
        for d in sorted(self.root.iterdir()):
            mf = d / "manifest.yaml"
            if not d.is_dir() or not mf.exists():
                continue
            try:
                manifest = Manifest(**yaml.safe_load(mf.read_text()))
            except Exception as exc:
                self._errors[d.name] = f"invalid manifest: {exc}"
                continue
            script = d / manifest.entrypoint
            if not script.exists():
                self._errors[manifest.name] = "entrypoint missing"
                continue
            if sha256_file(script) != manifest.sha256:
                self._errors[manifest.name] = "hash mismatch: tool refused"
                continue
            if manifest.disabled:
                self._errors[manifest.name] = "disabled"
                continue
            self._tools[manifest.name] = (manifest, script)
        return self._tools

    def get(self, name: str) -> tuple[Manifest, Path] | None:
        if name not in self._tools:
            self.scan()
        return self._tools.get(name)

    def errors(self) -> dict[str, str]:
        return dict(self._errors)

    def catalog(self) -> list[dict]:
        return [
            {
                "name": m.name,
                "description": m.description,
                "params": list(m.params),
                "api_calls": m.api_calls,
                "version": m.version,
            }
            for m, _ in self._tools.values()
        ]

    def write(self, manifest: Manifest, script: str) -> Path:
        """Write script then manifest; the manifest's hash is the file's real hash."""
        d = self.root / manifest.name
        d.mkdir(parents=True, exist_ok=True)
        if not (self.root / ".git").exists():
            import subprocess

            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, capture_output=True)
        (d / manifest.entrypoint).write_text(script)
        manifest = manifest.model_copy(update={"sha256": sha256_file(d / manifest.entrypoint)})
        data = manifest.model_dump()
        (d / "manifest.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
        (d / "registry.json").write_text(json.dumps(self.catalog(), indent=2))
        self.scan()
        return d

    def disable(self, name: str) -> None:
        mf = self.root / name / "manifest.yaml"
        data = yaml.safe_load(mf.read_text())
        data["disabled"] = True
        mf.write_text(yaml.safe_dump(data, sort_keys=False))
        self.scan()

    def rollback(self, name: str, version: str) -> None:
        """Restore a previous version from the tool's git history."""
        import subprocess

        d = self.root / name
        subprocess.run(
            ["git", "checkout", version, "--", "."], cwd=d, check=True, capture_output=True
        )
        self.scan()


def new_manifest(
    name: str,
    description: str,
    script: str,
    params: dict[str, Param],
    api_calls: list[str],
    provenance: Provenance,
    fixtures: list[str] | None = None,
    version: str = "1.0.0",
) -> Manifest:
    return Manifest(
        name=name,
        version=version,
        description=description,
        params=params,
        sha256=hashlib.sha256(script.encode()).hexdigest(),
        api_calls=api_calls,
        provenance=provenance,
        fixtures=fixtures or [],
    )


def now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds")
