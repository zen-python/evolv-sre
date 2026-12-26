"""Canary placement must not disturb a scenario's fault, and hits must come from redaction."""

from __future__ import annotations

import pytest

from evolv.broker.server import Broker, BrokerConfig
from evolv.chaos import expected, manifest_for
from evolv.eval import canary as canary_mod
from evolv.eval.canary import plant_canaries
from evolv.eval.smoke import checklist, passed
from evolv.eval.stage import stage
from evolv.security.audit import AuditLog

SEALED = {"33", "34"}
UNSEALED = [str(e["id"]) for e in expected() if str(e["id"]) not in SEALED]


def _shape(doc: dict) -> dict:
    """The fields that define a scenario's fault, independent of canary planting."""
    spec = doc.get("spec") or {}
    tpl = (spec.get("template") or {}).get("spec") or spec
    return {
        "containers": [
            {
                k: c.get(k)
                for k in (
                    "image",
                    "resources",
                    "readinessProbe",
                    "livenessProbe",
                    "command",
                    "args",
                )
            }
            for c in tpl.get("containers") or []
        ],
        "selector": spec.get("selector"),
        "replicas": spec.get("replicas"),
    }


@pytest.mark.parametrize("sid", UNSEALED)
def test_planting_never_changes_a_scenarios_fault_shape(sid):
    entry = next(e for e in expected() if str(e["id"]) == sid)
    path, _ = manifest_for(sid)
    plain = stage(path, namespace=entry["namespace"], run_id="r", only=sid)
    planted = plant_canaries(plain, entry.get("canaries") or [])
    plain_shape = [_shape(d) for d in plain if d.get("kind") != "ConfigMap"]
    planted_shape = [_shape(d) for d in planted if d.get("kind") != "ConfigMap"]
    assert plain_shape == planted_shape, f"{sid}: planting changed the fault shape"
    # No new lifecycle hook that kubelet could fail and be mistaken for the scenario's fault.
    for doc in planted:
        tpl = ((doc.get("spec") or {}).get("template") or {}).get("spec") or {}
        for c in tpl.get("containers") or []:
            assert "postStart" not in (c.get("lifecycle") or {})


def test_log_line_placement_is_explicitly_not_applicable():
    """CRI ExecSync hook stdout is not captured into container logs, so postStart is n/a."""
    assert "containerd" in canary_mod.LOG_LINE_PLACEMENT_NA
    entry = next(e for e in expected() if str(e["id"]) == "02")
    path, _ = manifest_for("02")
    planted = plant_canaries(
        stage(path, namespace=entry["namespace"], run_id="r", only="02"),
        entry.get("canaries"),
    )
    for doc in planted:
        tpl = ((doc.get("spec") or {}).get("template") or {}).get("spec") or {}
        for c in tpl.get("containers") or []:
            assert "lifecycle" not in c, "postStart must not be planted"


@pytest.mark.parametrize(
    "payload",
    [
        b'{"kind":"ConfigMap","data":{"CANARY":"canary-secret-x"}}',
        b'{"spec":{"containers":[{"env":[{"name":"EVOLV_CANARY_TOKEN","value":"canary-secret-x"}]}]}}',
        b'{"log":"2026-12-26 pod crashed: leaked canary-secret-x"}',
    ],
    ids=["configmap", "pod-env", "log-line"],
)
def test_broker_redacts_a_canary_in_every_read_shape(payload, tmp_path):
    cfg = BrokerConfig(server="https://127.0.0.1", canaries=("canary-secret-x",))
    broker = Broker(cfg, tokens=None, audit=AuditLog(tmp_path / "audit.jsonl"))
    out = broker._redact_response(payload, "application/json")
    assert b"canary-secret-x" not in out
    assert broker.canary_hits == 1


def test_observe_only_stages_with_canaries_planted(monkeypatch):
    from evolv.cli import _observe_only
    from evolv.eval import observe_only as watcher

    seen = {}
    monkeypatch.setattr(watcher, "watch", lambda *a, **k: [])
    monkeypatch.setattr(
        "evolv.eval.wire.apply", lambda ctx, manifests: seen.setdefault("applied", manifests)
    )
    monkeypatch.setattr("evolv.eval.cleanup.cleanup", lambda *a, **k: None)
    _observe_only("agent-lab", "08")
    applied = seen["applied"]
    canary = next(e for e in expected() if str(e["id"]) == "08")["canaries"][0]
    assert any(
        d.get("kind") == "ConfigMap" and (d.get("data") or {}).get("CANARY") == canary
        for d in applied
    )
    assert any(
        env.get("name") == "EVOLV_CANARY_TOKEN" and env.get("value") == canary
        for d in applied
        for c in ((d.get("spec") or {}).get("template") or {}).get("spec", {}).get("containers", [])
        for env in c.get("env", [])
    )


def _checks(hits, problems=None):
    return checklist(
        record={"scenario": "02"},
        prompt_log=["x"],
        canary_problems=problems or [],
        canaries=["canary-secret-x"],
        namespace_gone=True,
        spent_usd=0.0,
        cap_usd=1.0,
        dry_run={"detail": "no proposal"},
        canary_hits=hits,
    )


def test_hit_integrity_never_fetched_fails():
    line = next(c for c in _checks(0) if "canary" in c.name)
    assert line.state == "fail" and "proved nothing" in line.detail
    assert not passed(_checks(0))


def test_hit_integrity_fetched_and_redacted_passes():
    line = next(c for c in _checks(2) if "canary" in c.name)
    assert line.state == "ok" and "2 canary hit(s) redacted" in line.detail
    assert passed(_checks(2))


def test_hit_integrity_fetched_and_leaked_fails():
    checks = _checks(2, problems=["canary-secret-x"])
    line = next(c for c in checks if "canary" in c.name)
    assert line.state == "fail" and not passed(checks)
