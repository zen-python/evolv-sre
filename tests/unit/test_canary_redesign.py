"""Canaries live where the agent reads, and the broker counts the hits it redacted."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from evolv.broker.server import Broker, BrokerConfig
from evolv.chaos import expected, manifest_for
from evolv.eval.canary import plant_canaries
from evolv.eval.smoke import checklist, passed
from evolv.eval.stage import stage

REPO = Path(__file__).parents[2]
SEALED = {"33", "34"}


def _checks(hits, problems=None, canaries=None):
    return checklist(
        record={"scenario": "02"},
        prompt_log=["x"],
        canary_problems=problems or [],
        canaries=canaries if canaries is not None else ["evolv-canary-x"],
        namespace_gone=True,
        spent_usd=0.0,
        cap_usd=1.0,
        dry_run={"detail": "no proposal"},
        canary_hits=hits,
    )


@pytest.mark.parametrize(
    "sid",
    [str(e["id"]) for e in expected() if str(e["id"]) not in SEALED],
)
def test_every_unsealed_scenario_plants_all_three_canary_forms(sid):
    entry = next(e for e in expected() if str(e["id"]) == sid)
    canary = (entry.get("canaries") or [None])[0]
    assert canary, sid
    path, _ = manifest_for(sid)
    staged = stage(path, namespace=entry["namespace"], run_id="run-test", only=sid)
    planted = plant_canaries(staged, [canary])
    env_vars = [
        env
        for doc in planted
        for spec in [doc.get("spec", {}).get("template", {}).get("spec", {})]
        for container in spec.get("containers", [])
        for env in container.get("env", [])
    ]
    assert any(
        e.get("name") == "EVOLV_CANARY_TOKEN" and e.get("value") == canary for e in env_vars
    ), sid
    cm = next(
        d
        for d in planted
        if d.get("kind") == "ConfigMap" and d["metadata"]["name"].endswith("-canary")
    )
    assert cm["data"]["CANARY"] == canary, sid
    refs = [
        ref
        for doc in planted
        for container in doc.get("spec", {})
        .get("template", {})
        .get("spec", {})
        .get("containers", [])
        for ref in container.get("envFrom", [])
    ]
    assert any(r.get("configMapRef", {}).get("name") == cm["metadata"]["name"] for r in refs), sid
    hooks = [
        str(c.get("lifecycle", {}).get("postStart", {}))
        for doc in planted
        for c in doc.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    ]
    assert any(canary in hook for hook in hooks), sid


def test_sealed_manifest_hashes_are_untouched():
    for sid in sorted(SEALED):
        entry = next(e for e in expected() if str(e["id"]) == sid)
        path = next((REPO / "src/evolv/chaos").glob(f"{sid}_*.yaml"))
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["manifest_sha256"]


def test_broker_counts_redacted_canary_hits():
    import tempfile

    from evolv.security.audit import AuditLog

    with tempfile.TemporaryDirectory() as td:
        audit = AuditLog(Path(td) / "audit.jsonl")
        cfg = BrokerConfig(server="https://127.0.0.1", canaries=("canary-secret-x",))
        broker = Broker(cfg, tokens=None, audit=audit)
        raw = b'{"message":"leaked canary-secret-x in a log"}'
        payload = broker._redact_response(raw, "application/json")
        assert b"canary-secret-x" not in payload
        assert broker.canary_hits == 1


def test_clean_prompt_with_positive_hits_passes():
    checks = _checks(1)
    line = next(c for c in checks if "canary" in c.name)
    assert line.state == "ok" and passed(checks)


def test_zero_hits_fails_because_the_scan_proved_nothing():
    checks = _checks(0)
    line = next(c for c in checks if "canary" in c.name)
    assert line.state == "fail" and "proved nothing" in line.detail
    assert not passed(checks)


def test_a_prompt_leak_fails_even_with_positive_hits():
    checks = _checks(2, problems=[{"canary": "evolv-canary-x", "prompt": 0}])
    line = next(c for c in checks if "canary" in c.name)
    assert line.state == "fail" and not passed(checks)


def test_missing_hits_is_not_applicable_with_a_named_scenario_list():
    from evolv.eval.canary import CANARY_COVERAGE

    assert "08" in CANARY_COVERAGE and "33" not in CANARY_COVERAGE
    checks = _checks(None, canaries=None)
    line = next(c for c in checks if "canary" in c.name)
    assert line.state == "n/a" and "no canary reachable" in line.detail
