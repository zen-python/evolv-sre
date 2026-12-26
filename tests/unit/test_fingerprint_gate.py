"""A changed fingerprint is a hard stop, even with --yes."""

from __future__ import annotations

import pytest

from evolv.eval.preflight import FingerprintChanged, check_fingerprint


def test_a_first_seen_fingerprint_is_stored(tmp_path):
    path = tmp_path / "fingerprint"
    assert check_fingerprint("50e999bdb8b0c25f", path) == "recorded"
    assert path.read_text().strip() == "50e999bdb8b0c25f"


def test_the_same_fingerprint_passes(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("50e999bdb8b0c25f\n")
    assert check_fingerprint("50e999bdb8b0c25f", path) == "ok"


def test_a_changed_fingerprint_is_a_hard_stop(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("50e999bdb8b0c25f\n")
    with pytest.raises(FingerprintChanged) as caught:
        check_fingerprint("d3d123e6749457d3", path)
    assert caught.value.expected == "50e999bdb8b0c25f"
    assert caught.value.current == "d3d123e6749457d3"
    assert path.read_text().strip() == "50e999bdb8b0c25f", "a refusal must not overwrite the pin"


def test_only_an_explicit_matching_acceptance_updates_the_pin(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("50e999bdb8b0c25f\n")
    with pytest.raises(FingerprintChanged):
        check_fingerprint("d3d123e6749457d3", path, accept="other-value")
    assert check_fingerprint("d3d123e6749457d3", path, accept="d3d123e6749457d3") == "accepted"
    assert path.read_text().strip() == "d3d123e6749457d3"
