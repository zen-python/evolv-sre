"""Footprint contract: headless runs stay lean and TUI mode is opt-in.

The heavy layers (Textual, the LLM provider, the Kubernetes client) are imported on
first use, so a `diagnose` run or a `--help` never pays for the TUI's process. The
test spawns real interpreters: measuring an already-warm test process would prove
nothing.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.slow

# Idle ceiling for a fresh headless process, with headroom over the observed ~24 MB.
HEADLESS_RSS_MB = 150

PROBE = textwrap.dedent(
    """
    import importlib, json, resource, sys
    importlib.import_module(sys.argv[1])
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(json.dumps({"mb": round(peak, 1), "modules": sorted(sys.modules)}))
    """
)


def _probe(module: str) -> dict:
    out = subprocess.run(
        [sys.executable, "-c", PROBE, module],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "src"},
    )
    return json.loads(out.stdout)


def test_headless_cli_is_lean():
    report = _probe("evolv.cli")
    loaded = set(report["modules"])
    assert report["mb"] <= HEADLESS_RSS_MB, report["mb"]
    assert "textual" not in loaded, "Textual must load only in TUI mode"
    assert not any(m == "openai" or m.startswith("openai.") for m in loaded), "LLM client loaded"
    assert "lightkube" not in loaded, "Kubernetes client loaded on import"


def test_tui_loads_textual_lazily():
    headless = set(_probe("evolv.cli")["modules"])
    tui = set(_probe("evolv.tui.app")["modules"])
    assert "textual" not in headless
    assert "textual" in tui
