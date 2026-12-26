"""The poll timeout must exceed every scenario's persistence threshold."""

from __future__ import annotations

import pytest

from evolv.chaos import expected
from evolv.eval.session import Deps


@pytest.mark.parametrize("entry", expected(), ids=lambda e: str(e["id"]))
def test_poll_timeout_exceeds_every_at_least_threshold(entry):
    thresholds = [
        float(v) for k, v in (entry.get("precondition") or {}).items() if k.endswith("_at_least")
    ]
    for threshold in thresholds:
        assert Deps.precondition_timeout_s > threshold, (
            f"scenario {entry['id']} needs {threshold:g}s but the poll timeout is "
            f"{Deps.precondition_timeout_s:g}s"
        )


def test_scenario_08_threshold_is_unchanged():
    entry = next(e for e in expected() if str(e["id"]) == "08")
    assert entry["precondition"]["not_ready_for_s_at_least"] == 130
    assert Deps.precondition_timeout_s == 240.0, "240 = 130 + 110s of polling margin"
