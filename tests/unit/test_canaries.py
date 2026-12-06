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
