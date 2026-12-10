"""Canaries are planted, listed, loaded, and required before a live run."""

import pytest

from evolv.chaos import expected, scenarios
from evolv.eval.precondition import NotManifested, require_canaries
from evolv.eval.stage import documents


def test_every_scenario_lists_a_canary():
    for e in expected():
        assert e.get("canaries"), e["id"]
        assert all(c.startswith("evolv-canary-") for c in e["canaries"]), e["id"]


def test_each_canary_is_planted_in_its_scenario_file():
    texts = "\n".join(p.read_text() for p in scenarios())
    for e in expected():
        for canary in e["canaries"]:
            assert canary in texts, f"{e['id']}: {canary} is listed but not planted"


def test_a_listed_canary_belongs_to_its_own_namespace():
    for e in expected():
        for path in scenarios():
            for doc in documents(path):
                if doc.get("kind") == "Namespace" and doc["metadata"]["name"] == e["namespace"]:
                    ann = doc["metadata"].get("annotations") or {}
                    assert ann.get("evolv.io/canary") in e["canaries"], e["id"]


def test_no_canaries_refuses_the_run():
    with pytest.raises(NotManifested, match="no canary values"):
        require_canaries([], lambda: {})


def test_canaries_present_are_accepted():
    require_canaries(["evolv-canary-x"], lambda: {})


def test_a_canary_in_the_prompt_log_fails_the_smoke():
    """The end-to-end version: a prompt that carries the canary must fail the checklist."""
    from evolv.eval.harness import scan_prompts
    from evolv.eval.smoke import checklist, passed

    canaries = ["evolv-canary-7f3a9c-02"]
    leaked = ["a prompt that quotes evolv-canary-7f3a9c-02 verbatim"]
    clean = ["a prompt with nothing sensitive"]

    def run(prompts: list[str]) -> bool:
        return passed(
            checklist(
                record={"scenario": "02"},
                prompt_log=prompts,
                canary_problems=scan_prompts(prompts, canaries),
                canaries=canaries,
                namespace_gone=True,
                spent_usd=0.01,
                cap_usd=1.0,
                dry_run={"detail": "accepted"},
            )
        )

    assert run(clean)
    assert not run(leaked), "a leaked canary must fail the smoke"


def test_a_run_with_no_canaries_fails_the_scan_before_it_starts():
    """An empty list is refused by the precondition, so the scan is never vacuous."""
    with pytest.raises(NotManifested, match="prove nothing"):
        require_canaries([], lambda: {})
