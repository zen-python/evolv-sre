"""Run mechanics: the lab identity, random names, held-out protocol, clean outputs."""

import subprocess

import pytest

from evolv.eval.harness import RunRecord
from evolv.eval.live import (
    FixtureNotClean,
    Naming,
    WrongCluster,
    assert_clean,
    burned,
    report,
    scan_outputs,
    verify_cluster,
)


def test_another_cluster_is_refused():
    with pytest.raises(WrongCluster, match="only against"):
        verify_cluster("prod")


def test_an_unreachable_lab_is_refused():
    with pytest.raises(WrongCluster, match="not reachable"):
        verify_cluster("agent-lab", run=lambda a: subprocess.CompletedProcess(a, 1, "", "no"))


def test_a_reachable_lab_is_accepted():
    ok = subprocess.CompletedProcess([], 0, '{"major":"1"}', "")
    assert verify_cluster("agent-lab", run=lambda a: ok) == "agent-lab"


def test_names_and_namespaces_are_random_but_reproducible():
    a, b = Naming(seed=7, attempt=1), Naming(seed=7, attempt=1)
    c = Naming(seed=7, attempt=2)
    assert a.namespace("02") == b.namespace("02")
    assert a.namespace("02") != c.namespace("02")
    assert a.namespace("02").startswith("agent-chaos-02-")
    assert a.workload("hog") != c.workload("hog")


def test_a_held_out_scenario_is_burned_only_after_a_change():
    assert burned("09", changed_since_results=True)
    assert not burned("09", changed_since_results=False)
    assert not burned("02", changed_since_results=True)


def test_a_key_in_any_output_is_reported(tmp_path):
    good = tmp_path / "runs.json"
    good.write_text('{"model": "gpt-6-luna"}')
    assert scan_outputs([good]) == []
    bad = tmp_path / "fixture.jsonl"
    bad.write_text('{"prompt": "use sk-abcdefghijklmnopqrst"}')
    assert scan_outputs([bad])
    with pytest.raises(FixtureNotClean, match="credential-shaped"):
        assert_clean([bad])


def test_a_bearer_header_in_an_output_is_reported(tmp_path):
    f = tmp_path / "audit.jsonl"
    f.write_text('{"header": "Authorization: Bearer abcdefghij"}')
    assert scan_outputs([f])


def test_the_report_gives_k_over_n_and_categories_not_one_rate():
    records = [RunRecord("02", i, "m", 100, 0.01, 6, "conclusive", "crash_oom") for i in range(5)]
    records.append(RunRecord("05", 1, "m", 100, 0.01, 4, "likely", "scheduling_resources"))
    records.append(RunRecord("09", 1, "m", 100, 0.01, 9, "conclusive", "image_pull", held_out=True))
    text = report(
        records,
        {"02": "crash_oom", "05": "network_selector", "09": "image_pull"},
        burned_ids={"09"},
    )
    assert "02" in text and "5/5" in text
    assert "05" in text and "0/1" in text
    assert "held out" in text and "BURNED" in text
    assert "failure categories:" in text and "crash_oom=5" in text


def test_a_namespace_is_lowercase_even_for_an_uppercase_id():
    """Kubernetes namespaces are DNS-1123: `agent-chaos-D1-x` would be rejected."""
    naming = Naming(seed=3, attempt=1)
    for sid in ("D1", "I1", "02"):
        ns = naming.namespace(sid)
        assert ns == ns.lower(), ns
        assert ns.startswith(f"agent-chaos-{sid.lower()}-")
