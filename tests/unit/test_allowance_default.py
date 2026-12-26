"""The shipped table stands unless a session explicitly tightens max_output_tokens."""

from __future__ import annotations

import pytest

from evolv.eval.harness import Caps
from evolv.eval.runner_live import parse_caps
from evolv.eval.smoke import checklist
from evolv.graph.limits import BY_KIND, for_kind


def test_the_default_cap_does_not_clamp_any_kind():
    caps = Caps()
    assert caps.max_output_tokens is None
    for key, limit in BY_KIND.items():
        capped = caps.max_output_tokens
        allowance = (
            min(limit.max_completion_tokens, capped) if capped else limit.max_completion_tokens
        )
        assert allowance == limit.max_completion_tokens, key


def test_an_explicit_cap_still_tightens():
    caps = parse_caps("max_output_tokens=4096")
    assert caps.max_output_tokens == 4096
    limit = for_kind("script")
    assert min(limit.max_completion_tokens, caps.max_output_tokens) == 4096


def test_the_allowance_mismatch_has_its_own_checklist_line():
    checks = checklist(
        record={"scenario": "02"},
        prompt_log=["x"],
        canary_problems=[],
        canaries=None,
        namespace_gone=True,
        spent_usd=0.0,
        cap_usd=1.0,
        dry_run=None,
        allowance_mismatch="allowance_mismatch: script sent 4096, table says 12000",
    )
    line = next(c for c in checks if "allowance table" in c.name)
    assert line.state == "fail" and "script sent 4096" in line.detail
    totals = next(c for c in checks if "per-call rows" in c.name)
    assert totals.state == "ok"


@pytest.mark.parametrize("body", ["404 Not Found", "404 page not found"])
def test_a_404_mint_failure_names_the_missing_bootstrap_identity(body):
    from evolv.eval.preflight import classify_mint_error

    text = classify_mint_error(RuntimeError(f"Client error '{body}' for url 'https://x/.../token'"))
    assert "evolv/evolv-sa" in text and "bootstrap" in text
